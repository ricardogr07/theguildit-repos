import unittest
from datetime import datetime, timezone

from demo import check_quota, check_window, inspect_plan


def item(kind, name, actions, **after):
    address = f"{kind}.{name}"
    return {"address": address, "type": kind,
            "change": {"actions": actions, "after": after or None}}


def up_plan():
    vm = item("azurerm_linux_virtual_machine", "demo[0]", ["create"],
              size="Standard_D2as_v4", location="eastus")
    disk = item("azurerm_virtual_machine_data_disk_attachment", "data[0]", ["create"], lun=0)
    schedule = item("azurerm_dev_test_global_vm_shutdown_schedule", "demo[0]",
                    ["create"], enabled=True, timezone="UTC", daily_recurrence_time="0300")
    return {"resource_changes": [vm, disk, schedule],
            "variables": {"shutdown_utc": {"value": "0300"}, "vm_size": {"value": "Standard_D2as_v4"}}}


class DemoOperatorTest(unittest.TestCase):
    def test_quota_requires_both_regional_and_family_capacity(self):
        quota = [
            {"name": {"value": "cores"}, "limit": "10", "currentValue": "8"},
            {"name": {"value": "standardDASv4Family"}, "limit": 10, "currentValue": "0"},
            {"name": {"value": "standardBasv2Family"}, "limit": 0, "currentValue": 0},
            {"name": {"value": "unrelated"}, "limit": "unlimited", "currentValue": "n/a"},
        ]
        check_quota(quota, "Standard_D2as_v4")
        with self.assertRaises(ValueError):
            check_quota(quota, "Standard_B2als_v2")
        quota[0]["currentValue"] = 9
        with self.assertRaises(ValueError):
            check_quota(quota, "Standard_D2as_v4")

    def test_window_accepts_one_daily_hour_without_midnight_overflow(self):
        self.assertEqual(check_window("0300", datetime(2026, 12, 1, 2, 5, tzinfo=timezone.utc)), 55)
        self.assertEqual(check_window("0030", datetime(2026, 12, 1, 23, 35, tzinfo=timezone.utc)), 55)
        self.assertEqual(check_window("0300", datetime(2026, 12, 1, 2, 20, tzinfo=timezone.utc)), 40)
        for hour, minute in [(1, 59), (2, 21), (3, 0)]:
            with self.assertRaises(ValueError):
                check_window("0300", datetime(2026, 12, 1, hour, minute, tzinfo=timezone.utc))

    def test_down_accepts_compute_removal_and_rejects_persistent_destruction(self):
        vm = item("azurerm_linux_virtual_machine", "demo[0]", ["delete"])
        public_ip = item("azurerm_public_ip", "demo", ["delete"])
        self.assertTrue(inspect_plan({"resource_changes": [vm]}, "down"))
        self.assertFalse(inspect_plan({"resource_changes": []}, "down"))
        with self.assertRaises(ValueError):
            inspect_plan({"resource_changes": [public_ip]}, "down")
        with self.assertRaises(ValueError):
            inspect_plan({"resource_changes": [item("azurerm_public_ip", "demo", ["update"])]}, "down")

    def test_up_must_create_a_shutdown_schedule_with_vm(self):
        self.assertTrue(inspect_plan(up_plan(), "up"))
        plan = up_plan()
        schedule = plan["resource_changes"].pop()
        with self.assertRaises(ValueError):
            inspect_plan(plan, "up")
        plan["resource_changes"].append(schedule)
        schedule["change"]["after"]["enabled"] = False
        with self.assertRaises(ValueError):
            inspect_plan(plan, "up")

    def test_up_rejects_expensive_scope_or_mismatched_shutdown(self):
        plan = up_plan()
        plan["resource_changes"].append(item("azurerm_linux_virtual_machine", "costly[9]", ["create"]))
        with self.assertRaisesRegex(ValueError, "costly"):
            inspect_plan(plan, "up")
        plan = up_plan()
        plan["variables"]["shutdown_utc"]["value"] = "0400"
        with self.assertRaisesRegex(ValueError, "match"):
            inspect_plan(plan, "up")

    def test_plan_rejects_a_data_disk_outside_the_budget(self):
        plan = up_plan()
        plan["resource_changes"].append(item("azurerm_managed_disk", "data", ["create"],
                                             disk_size_gb=1024, storage_account_type="Premium_LRS"))
        with self.assertRaisesRegex(ValueError, "8 GiB"):
            inspect_plan(plan, "up")

    def test_replacements_are_never_applied_by_up_or_down(self):
        vm = item("azurerm_linux_virtual_machine", "demo[0]", ["delete", "create"])
        for operation in ("up", "down"):
            with self.assertRaises(ValueError):
                inspect_plan({"resource_changes": [vm]}, operation)


if __name__ == "__main__":
    unittest.main()
