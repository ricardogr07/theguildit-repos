output "fqdn" {
  description = "Persistent Azure DNS name, retained when instance_count is zero."
  value       = azurerm_public_ip.demo.fqdn
}

output "public_ip" {
  description = "Persistent static IPv4 address."
  value       = azurerm_public_ip.demo.ip_address
}

output "resource_group_name" {
  value = azurerm_resource_group.demo.name
}

output "vm_name" {
  description = "Current VM name, or null when down."
  value       = try(azurerm_linux_virtual_machine.demo[0].name, null)
}
