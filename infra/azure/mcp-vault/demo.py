"""Operate the AZ-900 demo using a saved and inspected Terraform plan."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

SUBSCRIPTION = "AZ-900"
MODULE = Path(__file__).resolve().parent
ROOT = MODULE.parents[2]
PROJECT = "projects/mcp-vault-search"
VM = "azurerm_linux_virtual_machine.demo[0]"
ATTACHMENT = "azurerm_virtual_machine_data_disk_attachment.data[0]"
SCHEDULE = "azurerm_dev_test_global_vm_shutdown_schedule.demo[0]"
QUOTA_FAMILIES = {
    "Standard_B2als_v2": "standardbasv2family",
    "Standard_D2as_v4": "standarddasv4family",
}
PERSISTENT = {
    "azurerm_resource_group.demo", "azurerm_virtual_network.demo", "azurerm_subnet.demo",
    "azurerm_network_security_group.demo", "azurerm_network_security_rule.https",
    "azurerm_network_security_rule.ssh", "azurerm_public_ip.demo",
    "azurerm_network_interface.demo", "azurerm_network_interface_security_group_association.demo",
    "azurerm_managed_disk.data",
}


def check_window(shutdown: str, now: datetime) -> int:
    if not re.fullmatch(r"(?:[01]\d|2[0-3])[0-5]\d", shutdown):
        raise ValueError("Use a valid HHmm UTC shutdown time")
    utc = now.astimezone(timezone.utc)
    minutes = (int(shutdown[:2]) * 60 + int(shutdown[2:]) - (utc.hour * 60 + utc.minute)) % 1440
    if not 40 <= minutes <= 60:
        raise ValueError("Start the demo 40 to 60 minutes before its fixed UTC shutdown")
    return minutes


def inspect_plan(plan: dict, operation: str) -> bool:
    changes = {item["address"]: item for item in plan.get("resource_changes", [])}
    transitions = {
        address: item["change"]["actions"]
        for address, item in changes.items()
        if item["change"]["actions"] not in (["no-op"], ["read"])
    }
    if operation == "down":
        if any(address not in {VM, ATTACHMENT, SCHEDULE} or actions != ["delete"]
               for address, actions in transitions.items()):
            raise ValueError("Down may delete only the VM, disk attachment and shutdown schedule")
        return bool(transitions)
    for address, actions in transitions.items():
        if address not in PERSISTENT | {VM, ATTACHMENT, SCHEDULE} or actions != ["create"]:
            raise ValueError(f"Up cannot apply {actions} for {address}")
    if transitions:
        if not {VM, ATTACHMENT, SCHEDULE} <= changes.keys():
            raise ValueError("Up requires exactly the demo VM, data attachment and shutdown schedule")
        after = {address: changes[address]["change"]["after"] or {}
                 for address in (VM, ATTACHMENT, SCHEDULE)}
        if after[VM].get("size") not in QUOTA_FAMILIES or after[VM].get("location") != "eastus":
            raise ValueError("Unexpected VM size or region for the demo budget")
        variables = plan.get("variables", {})
        if after[VM]["size"] != variables.get("vm_size", {}).get("value"):
            raise ValueError("The planned VM size must match the quota check")
        disk = changes.get("azurerm_managed_disk.data", {}).get("change", {}).get("after")
        if disk and (disk.get("disk_size_gb"), disk.get("storage_account_type")) != (8, "StandardSSD_LRS"):
            raise ValueError("The data disk must be the budgeted 8 GiB Standard SSD")
        if after[ATTACHMENT].get("lun") != 0:
            raise ValueError("The persistent disk must attach at LUN 0")
        shutdown = after[SCHEDULE]
        configured = variables.get("shutdown_utc", {}).get("value")
        if not shutdown.get("enabled") or shutdown.get("timezone") != "UTC":
            raise ValueError("Up requires an enabled UTC shutdown schedule")
        if shutdown.get("daily_recurrence_time") != configured:
            raise ValueError("The UTC window must match the actual planned schedule")
    return bool(transitions)


def within(deadline: float, maximum: int = 1200) -> int:
    remaining = int(deadline - time.monotonic())
    if remaining <= 0:
        raise ValueError("The demo startup window has expired")
    return min(remaining, maximum)


@contextmanager
def operator_lock():
    path = MODULE / ".demo-operator.lock"
    with path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another up/down operation is running in this checkout") from exc
        yield


def run(*argv: str | Path, input: bytes | None = None, timeout: int = 1200) -> str:
    executable, *args = map(str, argv)
    resolved = shutil.which(executable)
    if not resolved:
        raise ValueError(f"Required command is unavailable: {executable}")
    result = subprocess.run(
        [resolved, *args], cwd=MODULE, env=os.environ, input=input,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{executable} failed with exit {result.returncode}\n{message}")
    return result.stdout.decode("utf-8", errors="replace").strip()


def azure(*args: str, **kwargs) -> str:
    return run("az", *args, "--subscription", SUBSCRIPTION, "--only-show-errors", **kwargs)


def check_quota(usage: list[dict], vm_size: str) -> None:
    required = {"cores", QUOTA_FAMILIES[vm_size]}
    try:
        remaining = {
            item["name"]["value"].lower(): int(item["limit"]) - int(item["currentValue"])
            for item in usage if item["name"]["value"].lower() in required
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Azure did not provide valid East US vCPU quotas") from exc
    if any(remaining.get(counter, 0) < 2 for counter in required):
        raise ValueError(f"AZ-900 needs two available East US vCPUs for {vm_size}")


def output() -> dict:
    return {name: item["value"] for name, item in json.loads(run("terraform", "output", "-json")).items()}


def require_backend() -> None:
    path = MODULE / os.environ.get("TF_DATA_DIR", ".terraform") / "terraform.tfstate"
    if not path.is_file():
        raise ValueError("Initialize the Azure Storage backend before operating the demo")
    backend = json.loads(path.read_text(encoding="utf-8"))["backend"]
    if backend["type"] != "azurerm" or backend["config"]["use_azuread_auth"] is not True:
        raise ValueError("The demo needs Azure Storage state with Entra authentication")


def public_result(fqdn: str, deadline: float) -> None:
    if not re.fullmatch(r"[a-z0-9-]+\.eastus\.cloudapp\.azure\.com", fqdn):
        raise ValueError("Unexpected Azure DNS name")
    while time.monotonic() < deadline:
        try:
            with urlopen(f"https://{fqdn}/mcp", timeout=5):
                raise ValueError("Anonymous MCP request unexpectedly succeeded")
        except HTTPError as exc:
            if exc.code == 401:
                return
        except (URLError, TimeoutError):
            pass
        time.sleep(5)
    raise ValueError("Public MCP did not return a trusted HTTPS 401 before the deadline")


def ssh_args(
    outputs: dict, scratch: Path, identity: Path | None, timeout: int = 360
) -> tuple[list[str], str]:
    ip = str(ipaddress.IPv4Address(outputs["public_ip"]))
    key = azure(
        "vm", "run-command", "invoke", "-g", outputs["resource_group_name"],
        "-n", outputs["vm_name"], "--command-id", "RunShellScript",
        "--scripts", "cat /etc/ssh/ssh_host_ed25519_key.pub",
        "--query", "value[0].message", "-o", "tsv",
        timeout=timeout,
    )
    match = re.search(r"(?m)^ssh-ed25519 ([A-Za-z0-9+/=]+)(?: [^\r\n]+)?\r?$", key)
    if not match:
        raise ValueError("Azure did not attest the VM's SSH Ed25519 host key")
    host_keys = scratch / "known_hosts"
    host_keys.write_text(f"{ip} ssh-ed25519 {match[1]}\n", encoding="ascii")
    known_hosts_option = f"UserKnownHostsFile={host_keys.as_posix()}"
    options = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
               "-o", "StrictHostKeyChecking=yes", "-o", known_hosts_option,
               "-o", "HostKeyAlgorithms=ssh-ed25519"]
    if identity:
        options.extend(["-i", str(identity), "-o", "IdentitiesOnly=yes"])
    return options, f"azureuser@{ip}"


def activate(outputs: dict, args, scratch: Path, deadline: float) -> None:
    options, target = ssh_args(outputs, scratch, args.identity, within(deadline, 360))
    run("ssh", *options, target, "sudo timeout 600 cloud-init status --wait", timeout=within(deadline, 620))
    archive = scratch / "release.tgz"
    run("git", "-C", ROOT, "archive", "--format=tar.gz", "-o", archive, "HEAD", PROJECT,
        timeout=within(deadline, 60))
    remote = "/home/azureuser/guildit-release.tgz"
    run("scp", *options, archive, f"{target}:{remote}", timeout=within(deadline, 120))
    fqdn = outputs["fqdn"]
    if not re.fullmatch(r"[a-z0-9-]+\.eastus\.cloudapp\.azure\.com", fqdn):
        raise ValueError("Unexpected Azure DNS name")
    if args.token_digests:
        run("ssh", *options, target, "sudo demo-host tokens", input=args.token_digests.read_bytes(),
            timeout=within(deadline, 60))
    run("ssh", *options, target, f"sudo demo-host deploy {remote} {fqdn}", timeout=within(deadline))
    public_result(fqdn, deadline)


def power_state(outputs: dict) -> str:
    return azure(
        "vm", "get-instance-view", "-g", outputs["resource_group_name"],
        "-n", outputs["vm_name"], "--query",
        "instanceView.statuses[?starts_with(code, 'PowerState/')].code | [0]", "-o", "tsv",
    )


def drain(outputs: dict, identity: Path | None, scratch: Path) -> None:
    if power_state(outputs) == "PowerState/deallocated":
        return
    options, target = ssh_args(outputs, scratch, identity)
    run("ssh", *options, target, "sudo demo-host down", timeout=1020)


def operate(args) -> None:
    require_backend()
    sub = azure("account", "show", "--query", "id", "-o", "tsv")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", sub):
        raise ValueError("Could not resolve the AZ-900 subscription")
    os.environ["ARM_SUBSCRIPTION_ID"] = sub
    with tempfile.TemporaryDirectory(prefix="guildit-demo-") as directory:
        scratch = Path(directory)
        saved = scratch / "demo.tfplan"
        run("terraform", "plan", "-input=false", "-lock-timeout=60s", f"-out={saved}",
            f"-var-file={args.config}", f"-var=subscription_id={sub}",
            f"-var=instance_count={int(args.operation == 'up')}")
        plan = json.loads(run("terraform", "show", "-json", saved))
        changed = inspect_plan(plan, args.operation)
        if args.preview:
            for item in plan.get("resource_changes", []):
                if item["change"]["actions"] != ["no-op"]:
                    print(item["address"], *item["change"]["actions"])
            return
        if not changed:
            print(f"{args.operation}: Terraform has no changes")
            if args.operation == "up":
                current = output()
                if power_state(current) != "PowerState/running":
                    raise ValueError("Run down to reconcile the automatically stopped VM before the next up")
                public_result(current["fqdn"], time.monotonic() + 30)
            return
        if args.operation == "down":
            if any(item["address"] == VM for item in plan.get("resource_changes", [])):
                drain(output(), args.identity, scratch)
            run("terraform", "apply", "-input=false", saved)
            print("Compute removed; disk and DNS retained")
            return

        variables = plan["variables"]
        minutes = check_window(variables["shutdown_utc"]["value"], datetime.now(timezone.utc))
        deadline = time.monotonic() + (minutes * 60) - 60
        prefix = variables["name_prefix"]["value"]
        counters = json.loads(azure("vm", "list-usage", "--location", "eastus", "-o", "json",
                                   timeout=within(deadline, 60)))
        check_quota(counters, variables["vm_size"]["value"])
        try:
            print("Applying the verified 1-VM plan", flush=True)
            run("terraform", "apply", "-input=false", saved, timeout=within(deadline))
            active = output()
            activate(active, args, scratch, deadline)
            print(f"MCP is responding at https://{active['fqdn']}/mcp")
        except (KeyboardInterrupt, ValueError, OSError, subprocess.SubprocessError):
            try:
                azure("vm", "deallocate", "-g", f"{prefix}-rg", "-n", f"{prefix}-vm", timeout=300)
            except (ValueError, OSError, subprocess.SubprocessError):
                print("Check the planned VM power state in AZ-900 immediately", flush=True)
            raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["up", "down"])
    parser.add_argument("--config", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--identity", type=lambda value: Path(value).resolve())
    parser.add_argument("--token-digests", type=lambda value: Path(value).resolve())
    parser.add_argument("--preview", action="store_true", help="Show the approved plan without creating resources")
    args = parser.parse_args()
    try:
        with operator_lock():
            operate(args)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
