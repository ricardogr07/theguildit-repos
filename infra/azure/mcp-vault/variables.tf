variable "subscription_id" {
  description = "Explicit AZ-900 subscription UUID; never inferred from the Azure CLI default."
  type        = string
  nullable    = false
  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.subscription_id))
    error_message = "Supply the authorized AZ-900 subscription UUID."
  }
}

variable "instance_count" {
  description = "One running VM for the bounded demo window, or zero to retain only persistent infrastructure."
  type        = number
  default     = 0
  validation {
    condition     = contains([0, 1], var.instance_count)
    error_message = "instance_count must be 0 or 1."
  }
}

variable "vm_size" {
  description = "Budgeted x86 VM, with 2 vCPUs and at least 4 GiB for the local sizing baseline."
  type        = string
  default     = "Standard_D2as_v4"
  validation {
    condition     = contains(["Standard_B2als_v2", "Standard_D2as_v4"], var.vm_size)
    error_message = "Choose one of the budgeted x86 VM sizes."
  }
}

variable "name_prefix" {
  description = "Stable name prefix; changing it would replace persistent resources."
  type        = string
  default     = "guildit-mcp"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,23}$", var.name_prefix))
    error_message = "Use 3-24 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "location" {
  description = "Budget and availability reference region. Re-evaluate the budget before changing it."
  type        = string
  default     = "eastus"
  validation {
    condition     = var.location == "eastus"
    error_message = "This budgeted demo is restricted to East US."
  }
}

variable "ssh_public_key" {
  description = "Public SSH key for azureuser. Never supply a private key."
  type        = string
  validation {
    condition     = can(regex("^ssh-(ed25519|rsa) [A-Za-z0-9+/=]+( .*)?$", trimspace(var.ssh_public_key)))
    error_message = "Supply one OpenSSH ed25519 or RSA public key."
  }
}

variable "ssh_cidr" {
  description = "Explicit single public IPv4 address of the operator, with /32."
  type        = string
  validation {
    condition     = can(cidrnetmask(var.ssh_cidr)) && can(regex("/32$", var.ssh_cidr)) && try(cidrhost(var.ssh_cidr, 0) != "0.0.0.0", false)
    error_message = "SSH requires one explicit IPv4 /32 address, never a subnet or 0.0.0.0."
  }
}

variable "dns_label" {
  description = "Region-unique stable label for <label>.eastus.cloudapp.azure.com."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,61}[a-z0-9]$", var.dns_label))
    error_message = "Use 3-63 lowercase alphanumeric or hyphen characters, starting with a letter and ending alphanumeric."
  }
}

variable "shutdown_utc" {
  description = "Daily deallocation failsafe in UTC HHmm; the operator wrapper bounds the start window against this time."
  type        = string
  nullable    = false
  validation {
    condition     = can(regex("^([01][0-9]|2[0-3])[0-5][0-9]$", var.shutdown_utc))
    error_message = "shutdown_utc must be a valid UTC HHmm time, for example 0300."
  }
}
