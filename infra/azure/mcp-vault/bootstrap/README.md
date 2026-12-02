# Host bootstrap (Ubuntu 24.04 amd64)

`cloud-init.yaml` is standalone, has no credentials and installs `demo-host`.
Its four embedded files are generated from the adjacent scripts:

```powershell
python infra/azure/mcp-vault/bootstrap/render_cloud_init.py
python infra/azure/mcp-vault/bootstrap/test_bootstrap.py
```

Run `bash -n` separately on `demo-host`, `mount-data.sh` and `setup.sh`.
Portable tests cover archive traversal/link rejection, token-map validation and
cloud-init synchronization. They do not exercise Azure mounts, apt, Docker builds,
ACME or a real VM. Docker and Compose v2 come from Ubuntu's signed Noble archive
(`docker.io`, `docker-compose-v2`, `docker-buildx`), with apt retries.

## Operator interface

Wait for `sudo cloud-init status --wait` before calling the helper. All commands
run as root and serialize through a host lock:

```sh
sudo demo-host setup
sudo demo-host deploy /home/azureuser/release.tgz demo.example.org
sudo demo-host deploy /home/azureuser/release.tgz demo.example.org acme@example.org
sudo demo-host tokens < /path/to/private/tester-sha256-map.json
sudo demo-host down
```

`deploy` accepts a local `git archive --format=tar.gz` of the repository root;
`projects/mcp-vault-search/compose.demo.yaml` must exist inside it. Supply only
reviewed source from a trusted administrator: Docker build executes that source
with host privileges. The extractor rejects links, special files, absolute paths,
parent traversal and oversized archives; it never extracts archive ownership or
setuid bits. A release failure can leave services stopped; inspect the failure
and retry deploy. The previous source remains on the OS disk at
`/opt/guildit-demo/previous` until the next deployment.

The application and build live under `/opt/guildit-demo` on the disposable OS
disk. `/srv/guildit-demo/{data,secrets,state}` stays on the retained LUN 0 disk.
Only an entirely zero-filled, unpartitioned LUN 0 is formatted. Existing disks
must have ext4 alone, the `GUILDIT_DEMO` label and the managed marker. Unknown
content, missing disk, conflicting mounts and accidental writes under the empty
mountpoint stop setup. The fstab uses the filesystem UUID; Docker requires the
mount before starting. Initial blank-disk verification reads the whole disk.

DB/Qdrant credentials are generated once and never printed. Do not replace them
as a password-rotation procedure: persisted PostgreSQL roles retain their old
passwords. Token JSON is a nonempty map of tester IDs to lowercase SHA256 digests
(never bearer tokens), stored atomically as UID/GID 10001 with mode 0400 in a
root-only directory. An initial random digest has no issued bearer token and
therefore grants nobody access. `tokens` recreates MCP if it is already deployed
so the Compose secret mount sees the replacement.

The database and Qdrant secret files live in a root-owned `0700` directory.
Compose mounts each file read-only into the matching services. The mounted
files are readable by the different service UIDs without exposing the host
directory to local users.

Only the checked-in public vault fixture is imported. Its success marker lives
on the retained disk, so VM recreation does not repeat a successful import.
`down` waits up to 90 seconds for containers to drain and never removes data.
Destroying a VM without first calling it skips that orderly drain.

Deployment selects C4's public Caddy configuration and HTTPS on 443. DNS and
inbound 443 must already point at the VM. Email is optional: with no address,
the generated OS-local Caddyfile omits the email directive. Caddy certificates
remain on the retained disk. Compose health checks do not prove external DNS,
certificate issuance or client trust; verify public HTTPS separately.
