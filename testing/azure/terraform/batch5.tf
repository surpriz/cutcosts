# Batch 5: one bad and one good case per CutCosts control (AZ-01 to AZ-18)
#
# Some resources are open to the Internet on purpose. They are empty, protected
# by a random password, and meant to be destroyed the same day.
# A few euros per day (load balancer, NAT gateway, VM, container, SQL Basic).
#
# Not here, on purpose:
# - AZ-06 / AZ-07: giving "Owner" to test accounts would be a real risk. Compare
#   the result with the "Access control (IAM)" page of the subscription.
# - AZ-19 / AZ-20: they need weeks of real usage.

locals {
  b5      = var.enable_batch_5 ? 1 : 0
  b5_tags = { Environment = var.environment, Project = var.project_name, Owner = var.owner_email }
}

resource "random_string" "b5" {
  count   = local.b5
  length  = 8
  upper   = false
  special = false
}

resource "random_password" "b5" {
  count       = local.b5
  length      = 32
  min_lower   = 1
  min_upper   = 1
  min_numeric = 1
  min_special = 1
}

# --- AZ-01, AZ-08, AZ-11: storage ---------------------------------------------

resource "azurerm_storage_account" "b5_bad" {
  count                           = local.b5
  name                            = "ccbad${random_string.b5[0].result}"
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  allow_nested_items_to_be_public = true
  enable_https_traffic_only       = false
  tags                            = local.b5_tags
}

resource "azurerm_storage_container" "b5_public" {
  count                 = local.b5
  name                  = "public-empty"
  storage_account_name  = azurerm_storage_account.b5_bad[0].name
  container_access_type = "blob"
}

resource "azurerm_storage_account" "b5_good" {
  count                           = local.b5
  name                            = "ccgood${random_string.b5[0].result}"
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = true
  tags                            = local.b5_tags
}

# --- AZ-02, AZ-14, AZ-16: disks and snapshots -----------------------------------

resource "azurerm_managed_disk" "b5" {
  for_each             = var.enable_batch_5 ? toset(["exported", "unattached", "deleted"]) : toset([])
  name                 = "${var.project_name}-b5-${each.key}"
  location             = azurerm_resource_group.main.location
  resource_group_name  = azurerm_resource_group.main.name
  storage_account_type = "Standard_LRS"
  create_option        = "Empty"
  disk_size_gb         = 4
  tags                 = local.b5_tags
}

resource "null_resource" "b5_export_link" {
  count    = local.b5
  triggers = { disk = azurerm_managed_disk.b5["exported"].id }

  provisioner "local-exec" {
    command = "az disk grant-access --ids ${self.triggers.disk} --duration-in-seconds 86400 --access-level Read --output none"
  }

  # Azure refuses to delete a disk while its link is active.
  provisioner "local-exec" {
    when    = destroy
    command = "az disk revoke-access --ids ${self.triggers.disk}"
  }
}

resource "azurerm_snapshot" "b5_orphan" {
  count               = local.b5
  name                = "${var.project_name}-b5-orphan"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  create_option       = "Copy"
  source_uri          = azurerm_managed_disk.b5["deleted"].id
  tags                = local.b5_tags
}

# Deletes the source outside Terraform. "terraform destroy" copes with it.
resource "null_resource" "b5_delete_source" {
  count      = local.b5
  depends_on = [azurerm_snapshot.b5_orphan]
  provisioner "local-exec" {
    command = "az disk delete --ids ${azurerm_managed_disk.b5["deleted"].id} --yes"
  }
}

# --- AZ-03, AZ-04: network security groups --------------------------------------

resource "azurerm_network_security_group" "b5_bad" {
  count               = local.b5
  name                = "${var.project_name}-b5-open"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.b5_tags

  dynamic "security_rule" {
    for_each = { ssh = [100, "22"], postgres = [110, "5432"] }
    content {
      name                       = security_rule.key
      priority                   = security_rule.value[0]
      direction                  = "Inbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_port_range          = "*"
      destination_port_range     = security_rule.value[1]
      source_address_prefix      = "*"
      destination_address_prefix = "*"
    }
  }
}

# Same opening, closed by an earlier deny: must NOT be reported.
resource "azurerm_network_security_group" "b5_good" {
  count               = local.b5
  name                = "${var.project_name}-b5-denied"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.b5_tags

  dynamic "security_rule" {
    for_each = { deny = [100, "Deny"], ssh = [200, "Allow"] }
    content {
      name                       = security_rule.key
      priority                   = security_rule.value[0]
      direction                  = "Inbound"
      access                     = security_rule.value[1]
      protocol                   = "Tcp"
      source_port_range          = "*"
      destination_port_range     = "22"
      source_address_prefix      = "*"
      destination_address_prefix = "*"
    }
  }
}

# An empty subnet: the group protects something, but no machine is exposed.
resource "azurerm_subnet" "b5" {
  count                = local.b5
  name                 = "${var.project_name}-b5-empty"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.0.50.0/24"]
}

resource "azurerm_subnet_network_security_group_association" "b5" {
  count                     = local.b5
  subnet_id                 = azurerm_subnet.b5[0].id
  network_security_group_id = azurerm_network_security_group.b5_bad[0].id
}

# --- AZ-05, AZ-11: SQL server open to the Internet, database without TDE -------

resource "azurerm_mssql_server" "b5" {
  count                        = local.b5
  name                         = "cc-b5-${random_string.b5[0].result}"
  resource_group_name          = azurerm_resource_group.main.name
  location                     = azurerm_resource_group.main.location
  version                      = "12.0"
  administrator_login          = "cutcoststest"
  administrator_login_password = random_password.b5[0].result
  minimum_tls_version          = "1.2"
  tags                         = local.b5_tags
}

resource "azurerm_mssql_firewall_rule" "b5" {
  count            = local.b5
  name             = "everyone"
  server_id        = azurerm_mssql_server.b5[0].id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "255.255.255.255"
}

resource "azurerm_mssql_database" "b5" {
  for_each  = var.enable_batch_5 ? toset(["clear", "encrypted"]) : toset([])
  name      = "b5-${each.key}"
  server_id = azurerm_mssql_server.b5[0].id
  sku_name  = "Basic"
  tags      = local.b5_tags
}

resource "null_resource" "b5_tde_off" {
  count = local.b5
  provisioner "local-exec" {
    command = "az sql db tde set --ids ${azurerm_mssql_database.b5["clear"].id} --status Disabled --output none"
  }
}

# --- AZ-12: secret in clear in a container (fake value) ------------------------

resource "azurerm_container_group" "b5" {
  count               = local.b5
  name                = "${var.project_name}-b5-secret"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  os_type             = "Linux"
  ip_address_type     = "None"
  restart_policy      = "Never"
  tags                = local.b5_tags

  container {
    name                         = "app"
    image                        = "mcr.microsoft.com/azuredocs/aci-helloworld:latest"
    cpu                          = "0.5"
    memory                       = "0.5"
    environment_variables        = { DB_PASSWORD = "fake-not-a-real-secret", LOG_LEVEL = "debug" }
    secure_environment_variables = { API_TOKEN = "fake-hidden-value" } # must not be reported
  }
}

# --- AZ-13: dangling DNS (zone never delegated: it exists only inside Azure) ----

resource "azurerm_dns_zone" "b5" {
  count               = local.b5
  name                = "cutcosts-${random_string.b5[0].result}.net"
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.b5_tags
}

resource "azurerm_dns_cname_record" "b5" {
  for_each = var.enable_batch_5 ? {
    gone  = "cutcosts-gone-${random_string.b5[0].result}.azurewebsites.net"
    alive = "www.microsoft.com"
  } : {}
  name                = each.key
  zone_name           = azurerm_dns_zone.b5[0].name
  resource_group_name = azurerm_resource_group.main.name
  ttl                 = 300
  record              = each.value
}

# --- AZ-15, AZ-17: addresses and load balancer ----------------------------------

resource "azurerm_public_ip" "b5" {
  for_each            = var.enable_batch_5 ? toset(["unused", "nat", "lb"]) : toset([])
  name                = "${var.project_name}-b5-${each.key}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = local.b5_tags
}

resource "azurerm_nat_gateway" "b5" {
  count               = local.b5
  name                = "${var.project_name}-b5-nat"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku_name            = "Standard"
  tags                = local.b5_tags
}

resource "azurerm_nat_gateway_public_ip_association" "b5" {
  count                = local.b5
  nat_gateway_id       = azurerm_nat_gateway.b5[0].id
  public_ip_address_id = azurerm_public_ip.b5["nat"].id
}

resource "azurerm_lb" "b5" {
  count               = local.b5
  name                = "${var.project_name}-b5-empty-lb"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Standard"
  tags                = local.b5_tags

  frontend_ip_configuration {
    name                 = "front"
    public_ip_address_id = azurerm_public_ip.b5["lb"].id
  }
}

resource "azurerm_lb_backend_address_pool" "b5" {
  count           = local.b5
  loadbalancer_id = azurerm_lb.b5[0].id
  name            = "empty"
}

resource "azurerm_lb_rule" "b5" {
  count                          = local.b5
  loadbalancer_id                = azurerm_lb.b5[0].id
  name                           = "web"
  protocol                       = "Tcp"
  frontend_port                  = 80
  backend_port                   = 80
  frontend_ip_configuration_name = "front"
  backend_address_pool_ids       = [azurerm_lb_backend_address_pool.b5[0].id]
}

# --- AZ-18: stopped but not deallocated (no public address) --------------------

resource "azurerm_network_interface" "b5" {
  count               = local.b5
  name                = "${var.project_name}-b5-nic"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  tags                = local.b5_tags

  ip_configuration {
    name                          = "internal"
    subnet_id                     = azurerm_subnet.private.id
    private_ip_address_allocation = "Dynamic"
  }
}

resource "azurerm_linux_virtual_machine" "b5" {
  count                           = local.b5
  name                            = "${var.project_name}-b5-stopped"
  location                        = azurerm_resource_group.main.location
  resource_group_name             = azurerm_resource_group.main.name
  size                            = "Standard_B1s"
  admin_username                  = "azureuser"
  admin_password                  = random_password.b5[0].result
  disable_password_authentication = false
  network_interface_ids           = [azurerm_network_interface.b5[0].id]
  tags                            = local.b5_tags

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "Standard_LRS"
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "0001-com-ubuntu-server-jammy"
    sku       = "22_04-lts-gen2"
    version   = "latest"
  }
}

resource "null_resource" "b5_stop" {
  count = local.b5
  provisioner "local-exec" {
    command = "az vm stop --ids ${azurerm_linux_virtual_machine.b5[0].id}"
  }
}

# --- What CutCosts must say, read by backend/scripts/run_azure_checks.py -------

output "b5_expected" {
  description = "Resources each control must report, and those it must not"
  value = var.enable_batch_5 ? {
    reported = {
      "AZ-01" = [azurerm_storage_account.b5_bad[0].id]
      "AZ-02" = [azurerm_managed_disk.b5["exported"].id]
      "AZ-03" = [azurerm_network_security_group.b5_bad[0].id]
      "AZ-04" = [azurerm_network_security_group.b5_bad[0].id]
      "AZ-05" = [azurerm_mssql_server.b5[0].id]
      "AZ-08" = [azurerm_storage_account.b5_bad[0].id] # with --ignore-ages
      "AZ-11" = [azurerm_storage_account.b5_bad[0].id, azurerm_mssql_database.b5["clear"].id]
      "AZ-12" = [azurerm_container_group.b5[0].id]
      "AZ-13" = [azurerm_dns_cname_record.b5["gone"].id]
      "AZ-14" = [azurerm_managed_disk.b5["unattached"].id] # with --ignore-ages
      "AZ-15" = [azurerm_public_ip.b5["unused"].id]
      "AZ-16" = [azurerm_snapshot.b5_orphan[0].id] # with --ignore-ages
      "AZ-17" = [azurerm_lb.b5[0].id]
      "AZ-18" = [azurerm_linux_virtual_machine.b5[0].id]
    }
    clean = {
      "AZ-01" = [azurerm_storage_account.b5_good[0].id]
      "AZ-02" = [azurerm_managed_disk.b5["unattached"].id]
      "AZ-03" = [azurerm_network_security_group.b5_good[0].id]
      "AZ-11" = [azurerm_storage_account.b5_good[0].id, azurerm_mssql_database.b5["encrypted"].id]
      "AZ-13" = [azurerm_dns_cname_record.b5["alive"].id]
      "AZ-15" = [azurerm_public_ip.b5["nat"].id, azurerm_public_ip.b5["lb"].id]
    }
  } : null
}
