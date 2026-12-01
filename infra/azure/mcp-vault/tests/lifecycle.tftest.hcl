mock_provider "azurerm" {
  mock_resource "azurerm_resource_group" {
    defaults = { name = "guildit-mcp-rg" }
  }
  mock_resource "azurerm_subnet" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Network/virtualNetworks/guildit-mcp-vnet/subnets/demo" }
  }
  mock_resource "azurerm_network_security_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Network/networkSecurityGroups/guildit-mcp-nsg" }
  }
  mock_resource "azurerm_network_interface" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Network/networkInterfaces/guildit-mcp-nic" }
  }
  mock_resource "azurerm_public_ip" {
    defaults = {
      id         = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Network/publicIPAddresses/guildit-mcp-ip"
      ip_address = "203.0.113.10"
      fqdn       = "guildit-test.eastus.cloudapp.azure.com"
    }
  }
  mock_resource "azurerm_managed_disk" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Compute/disks/guildit-mcp-data" }
  }
  mock_resource "azurerm_linux_virtual_machine" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/guildit-mcp-rg/providers/Microsoft.Compute/virtualMachines/guildit-mcp-vm" }
  }
}

variables {
  subscription_id = "00000000-0000-0000-0000-000000000001"
  ssh_public_key  = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJGB4xMb3WnlfQBu89c96JGHDjZLWsbwLfRcGxc5Ihhg test-only"
  ssh_cidr        = "203.0.113.25/32"
  dns_label       = "guildit-test"
  shutdown_utc    = "0200"
}

run "up" {
  # Mock apply seeds local test state so the subsequent down plan is a real
  # 1 -> 0 transition; no Azure provider calls are made.
  command = apply
  variables { instance_count = 1 }
  assert {
    condition     = length(azurerm_linux_virtual_machine.demo) == 1 && length(azurerm_virtual_machine_data_disk_attachment.data) == 1 && length(azurerm_dev_test_global_vm_shutdown_schedule.demo) == 1
    error_message = "Up must create exactly one VM, disk attachment and shutdown schedule."
  }
  assert {
    condition     = azurerm_linux_virtual_machine.demo[0].size == "Standard_B2als_v2" && azurerm_linux_virtual_machine.demo[0].os_disk[0].disk_size_gb == 32 && azurerm_linux_virtual_machine.demo[0].os_disk[0].storage_account_type == "Standard_LRS"
    error_message = "Keep the measured 4 GiB VM and 32 GiB disposable OS disk."
  }
  assert {
    condition     = azurerm_linux_virtual_machine.demo[0].source_image_reference[0].publisher == "Canonical" && azurerm_linux_virtual_machine.demo[0].source_image_reference[0].offer == "ubuntu-24_04-lts" && azurerm_linux_virtual_machine.demo[0].source_image_reference[0].sku == "server" && azurerm_linux_virtual_machine.demo[0].admin_username == "azureuser" && azurerm_linux_virtual_machine.demo[0].disable_password_authentication
    error_message = "Use Ubuntu 24.04 amd64 with key-only operator SSH."
  }
  assert {
    condition     = azurerm_managed_disk.data.disk_size_gb == 32 && azurerm_managed_disk.data.storage_account_type == "StandardSSD_LRS" && azurerm_virtual_machine_data_disk_attachment.data[0].lun == 0
    error_message = "Persistent data must use the E4 32 GiB LUN0 disk."
  }
  assert {
    condition     = azurerm_public_ip.demo.allocation_method == "Static" && azurerm_public_ip.demo.sku == "Standard" && azurerm_public_ip.demo.ip_version == "IPv4" && azurerm_public_ip.demo.domain_name_label == var.dns_label
    error_message = "DNS must belong to the persistent static Standard IPv4 address."
  }
  assert {
    condition     = azurerm_network_security_rule.ssh.source_address_prefix == var.ssh_cidr && azurerm_network_security_rule.ssh.destination_port_range == "22" && azurerm_network_security_rule.https.destination_port_range == "443"
    error_message = "Expose HTTPS and only the operator's /32 SSH source."
  }
  assert {
    condition     = azurerm_dev_test_global_vm_shutdown_schedule.demo[0].daily_recurrence_time == var.shutdown_utc && azurerm_dev_test_global_vm_shutdown_schedule.demo[0].timezone == "UTC" && azurerm_dev_test_global_vm_shutdown_schedule.demo[0].enabled
    error_message = "Every VM must have an enabled UTC shutdown failsafe."
  }
}

run "down" {
  command = plan
  variables { instance_count = 0 }
  assert {
    condition     = length(azurerm_linux_virtual_machine.demo) == 0 && length(azurerm_virtual_machine_data_disk_attachment.data) == 0 && length(azurerm_dev_test_global_vm_shutdown_schedule.demo) == 0
    error_message = "Down removes only compute, attachment and shutdown schedule."
  }
  assert {
    condition     = azurerm_managed_disk.data.disk_size_gb == 32 && azurerm_public_ip.demo.domain_name_label == var.dns_label && azurerm_network_interface.demo.name == "guildit-mcp-nic" && azurerm_network_security_group.demo.name == "guildit-mcp-nsg"
    error_message = "Down must retain data, IP/DNS, NIC and network security."
  }
  assert {
    condition     = output.vm_name == null
    error_message = "No VM name is available after down."
  }
}

run "reject_multiple_vms" {
  command = plan
  variables { instance_count = 2 }
  expect_failures = [var.instance_count]
}

run "reject_public_ssh" {
  command = plan
  variables { ssh_cidr = "0.0.0.0/0" }
  expect_failures = [var.ssh_cidr]
}

run "reject_invalid_shutdown" {
  command = plan
  variables { shutdown_utc = "2460" }
  expect_failures = [var.shutdown_utc]
}

run "reject_implicit_subscription" {
  command = plan
  variables { subscription_id = "" }
  expect_failures = [var.subscription_id]
}

run "reject_ipv6_ssh" {
  command = plan
  variables { ssh_cidr = "2001:db8::1/32" }
  expect_failures = [var.ssh_cidr]
}

run "reject_unbudgeted_region" {
  command = plan
  variables { location = "westus" }
  expect_failures = [var.location]
}
