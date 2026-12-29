variable "azure_subscription_id" {
  description = "Azure Subscription ID"
  type        = string
}

variable "azure_tenant_id" {
  description = "Azure Tenant ID"
  type        = string
}

variable "azure_region" {
  description = "Azure region for resources"
  type        = string
  default     = "westeurope"  # West Europe
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "test"
}

variable "project_name" {
  description = "Project name for resource naming"
  type        = string
  default     = "cutcosts-testing"
}

variable "owner_email" {
  description = "Email of the resource owner"
  type        = string
}

# Batch control variables
variable "enable_batch_1" {
  description = "Enable Batch 1 resources (Core - €68/month)"
  type        = bool
  default     = true
}

variable "enable_batch_2" {
  description = "Enable Batch 2 resources (Advanced - TBD)"
  type        = bool
  default     = false
}

variable "enable_batch_3" {
  description = "Enable Batch 3 resources (Advanced - ~€105/month: Container Apps, Virtual Desktop, Azure ML, App Service)"
  type        = bool
  default     = false
}

variable "enable_batch_4" {
  description = "Enable Batch 4 resources (Implemented scanners - ~€20/month: Redis, Synapse SQL Pool, Azure Files)"
  type        = bool
  default     = false
}

variable "enable_batch_5" {
  description = "Enable Batch 5 resources (one bad and one good case per CutCosts control, a few euros per day)"
  type        = bool
  default     = false
}

variable "ssh_public_key_path" {
  description = "Public key of the Batch 1 VM. Read only when Batch 1 is enabled"
  type        = string
  default     = "~/.ssh/id_rsa.pub"
}

variable "sql_region" {
  description = "Region of the Batch 5 SQL server. Azure closes some regions to new subscriptions"
  type        = string
  default     = "swedencentral"
}
