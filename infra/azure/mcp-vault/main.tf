locals {
  tags = {
    project    = "mcp-vault-search"
    checkpoint = "C5"
    purpose    = "bounded-demo"
  }
}

resource "azurerm_resource_group" "demo" {
  name     = "${var.name_prefix}-rg"
  location = var.location
  tags     = local.tags
}

resource "azurerm_virtual_network" "demo" {
  name                = "${var.name_prefix}-vnet"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  address_space       = ["10.42.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "demo" {
  name                 = "demo"
  resource_group_name  = azurerm_resource_group.demo.name
  virtual_network_name = azurerm_virtual_network.demo.name
  address_prefixes     = ["10.42.1.0/24"]
}

resource "azurerm_network_security_group" "demo" {
  name                = "${var.name_prefix}-nsg"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  tags                = local.tags
}

resource "azurerm_network_security_rule" "https" {
  name                        = "https"
  priority                    = 100
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_range      = "443"
  source_address_prefix       = "Internet"
  destination_address_prefix  = "*"
  resource_group_name         = azurerm_resource_group.demo.name
  network_security_group_name = azurerm_network_security_group.demo.name
}

resource "azurerm_network_security_rule" "ssh" {
  name                        = "operator-ssh"
  priority                    = 110
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_range      = "22"
  source_address_prefix       = var.ssh_cidr
  destination_address_prefix  = "*"
  resource_group_name         = azurerm_resource_group.demo.name
  network_security_group_name = azurerm_network_security_group.demo.name
}

resource "azurerm_public_ip" "demo" {
  name                = "${var.name_prefix}-ip"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  allocation_method   = "Static"
  sku                 = "Standard"
  ip_version          = "IPv4"
  domain_name_label   = var.dns_label
  tags                = local.tags
  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_network_interface" "demo" {
  name                = "${var.name_prefix}-nic"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  tags                = local.tags
  ip_configuration {
    name                          = "primary"
    subnet_id                     = azurerm_subnet.demo.id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.demo.id
  }
}

resource "azurerm_network_interface_security_group_association" "demo" {
  network_interface_id      = azurerm_network_interface.demo.id
  network_security_group_id = azurerm_network_security_group.demo.id
}

resource "azurerm_managed_disk" "data" {
  name                 = "${var.name_prefix}-data"
  location             = azurerm_resource_group.demo.location
  resource_group_name  = azurerm_resource_group.demo.name
  storage_account_type = "StandardSSD_LRS"
  create_option        = "Empty"
  disk_size_gb         = 32
  tags                 = local.tags
  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_linux_virtual_machine" "demo" {
  count                           = var.instance_count
  name                            = "${var.name_prefix}-vm"
  location                        = azurerm_resource_group.demo.location
  resource_group_name             = azurerm_resource_group.demo.name
  size                            = "Standard_B2als_v2"
  admin_username                  = "azureuser"
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.demo.id]
  custom_data                     = base64encode(file("${path.module}/bootstrap/cloud-init.yaml"))
  tags                            = local.tags

  admin_ssh_key {
    username   = "azureuser"
    public_key = trimspace(var.ssh_public_key)
  }
  os_disk {
    name                 = "${var.name_prefix}-os"
    caching              = "ReadWrite"
    storage_account_type = "Standard_LRS"
    disk_size_gb         = 32
  }
  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }
  depends_on = [azurerm_network_interface_security_group_association.demo]
}

resource "azurerm_virtual_machine_data_disk_attachment" "data" {
  count              = var.instance_count
  managed_disk_id    = azurerm_managed_disk.data.id
  virtual_machine_id = azurerm_linux_virtual_machine.demo[0].id
  lun                = 0
  caching            = "None"
}

resource "azurerm_dev_test_global_vm_shutdown_schedule" "demo" {
  count                 = var.instance_count
  virtual_machine_id    = azurerm_linux_virtual_machine.demo[0].id
  location              = azurerm_resource_group.demo.location
  enabled               = true
  daily_recurrence_time = var.shutdown_utc
  timezone              = "UTC"
  tags                  = local.tags
  notification_settings {
    enabled = false
  }
}
