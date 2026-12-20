"""DetectionRule database model."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


# Default detection rules (best practices)
DEFAULT_DETECTION_RULES = {
    # ============================================================================
    # AWS EBS VOLUMES - GRANULAR DETECTION (10 scenarios)
    # ============================================================================
    "ebs_volume_unattached": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_threshold_days": 30,
        "description": "EBS volumes that are not attached to any EC2 instance",
    },
    "ebs_volume_on_stopped_instance": {
        "enabled": True,
        "min_stopped_days": 30,
        "description": "EBS volumes attached to EC2 instances that have been stopped for 30+ days",
    },
    "ebs_volume_gp2_migration": {
        "enabled": True,
        "min_size_gb": 100,
        "description": "EBS gp2 volumes that should be migrated to gp3 for cost savings",
    },
    "ebs_volume_unnecessary_io2": {
        "enabled": True,
        "compliance_tags": [
            "compliance", "hipaa", "pci-dss", "sox", "gdpr", "iso27001",
            "critical", "production-critical", "high-availability"
        ],
        "description": "EBS io2 volumes without compliance requirements (99.999% durability not needed)",
    },
    "ebs_volume_overprovisioned_iops": {
        "enabled": True,
        "iops_overprovisioning_factor": 2.0,
        "description": "EBS volumes with provisioned IOPS exceeding baseline by 2x or more",
    },
    "ebs_volume_overprovisioned_throughput": {
        "enabled": True,
        "baseline_throughput_mbps": 125,
        "high_throughput_workload_tags": [
            "database", "analytics", "bigdata", "ml", "etl", "data-warehouse"
        ],
        "description": "EBS volumes with provisioned throughput exceeding gp3 baseline (125 MB/s)",
    },
    "ebs_volume_idle": {
        "enabled": True,
        "min_idle_days": 60,
        "max_ops_threshold": 0.1,
        "description": "EBS volumes with zero or near-zero I/O operations for 60+ days",
    },
    "ebs_volume_low_iops_usage": {
        "enabled": True,
        "max_iops_utilization_percent": 30,
        "safety_buffer_factor": 1.5,
        "min_observation_days": 30,
        "description": "EBS volumes using less than 30% of provisioned IOPS",
    },
    "ebs_volume_low_throughput_usage": {
        "enabled": True,
        "max_throughput_utilization_percent": 30,
        "min_observation_days": 30,
        "description": "EBS volumes using less than 30% of provisioned throughput",
    },
    "ebs_volume_type_downgrade": {
        "enabled": True,
        "min_savings_percent": 20,
        "safety_margin_iops": 1.5,
        "description": "EBS volumes that can be downgraded to cheaper volume types (20%+ savings)",
    },
    # ============================================================================
    # AWS ELASTIC IPS - GRANULAR DETECTION (10 scenarios)
    # ============================================================================
    "elastic_ip_unassociated": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "Elastic IPs that are not associated with any AWS resource",
    },
    "elastic_ip_on_stopped_instance": {
        "enabled": True,
        "min_stopped_days": 30,
        "description": "Elastic IPs associated with EC2 instances that have been stopped for 30+ days",
    },
    "elastic_ip_multiple_per_instance": {
        "enabled": True,
        "max_eips_per_instance": 1,
        "allow_multiple_eips_tags": [
            "multi-nic", "ha", "high-availability", "active-active",
            "failover", "floating-ip"
        ],
        "description": "EC2 instances with multiple Elastic IPs (unless tagged for high availability)",
    },
    "elastic_ip_on_detached_eni": {
        "enabled": True,
        "detached_eni_min_days": 7,
        "description": "Elastic IPs associated with detached ENIs for 7+ days",
    },
    "elastic_ip_never_used": {
        "enabled": True,
        "min_never_used_days": 7,
        "description": "Elastic IPs that have never been attached since allocation (7+ days)",
    },
    "elastic_ip_on_unused_nat_gateway": {
        "enabled": True,
        "nat_gateway_min_idle_days": 30,
        "nat_gateway_traffic_threshold_gb": 0.1,
        "description": "Elastic IPs on NAT Gateways with minimal traffic (<0.1 GB/month)",
    },
    "elastic_ip_idle": {
        "enabled": True,
        "min_idle_days": 30,
        "idle_network_threshold_bytes": 1_000_000,
        "min_observation_days": 30,
        "description": "Elastic IPs on active resources with zero or minimal network activity",
    },
    "elastic_ip_low_traffic": {
        "enabled": True,
        "low_traffic_threshold_gb": 1.0,
        "min_observation_days": 30,
        "description": "Elastic IPs with very low traffic (<1 GB/month for 30 days)",
    },
    "elastic_ip_unused_nat_gateway": {
        "enabled": True,
        "nat_gateway_zero_connections_days": 30,
        "description": "Elastic IPs on NAT Gateways with zero connections for 30+ days",
    },
    "elastic_ip_on_failed_instance": {
        "enabled": True,
        "max_status_check_failures": 7,
        "min_failed_days": 7,
        "description": "Elastic IPs on EC2 instances failing status checks for 7+ days",
    },
    # ============================================================================
    # AWS EBS SNAPSHOTS - GRANULAR DETECTION (10 scenarios)
    # ============================================================================
    "ebs_snapshot_orphaned": {
        "enabled": True,
        "min_age_days": 90,
        "require_orphaned_volume": True,
        "description": "EBS snapshots of volumes that no longer exist (orphaned for 90+ days)",
    },
    "ebs_snapshot_redundant": {
        "enabled": True,
        "max_snapshots_per_volume": 7,
        "description": "Redundant EBS snapshots (more than 7 snapshots per volume)",
    },
    "ebs_snapshot_unused_ami": {
        "enabled": True,
        "min_ami_unused_days": 180,
        "description": "EBS snapshots associated with AMIs that haven't been used for 180+ days",
    },
    "ebs_snapshot_old_unused": {
        "enabled": True,
        "old_unused_age_days": 365,
        "compliance_tags": ["Backup", "Compliance", "Governance", "Retention", "Legal"],
        "description": "Very old EBS snapshots (365+ days) without compliance tags",
    },
    "ebs_snapshot_from_deleted_instance": {
        "enabled": True,
        "description": "EBS snapshots from EC2 instances that have been deleted",
    },
    "ebs_snapshot_incomplete_failed": {
        "enabled": True,
        "max_pending_days": 7,
        "description": "EBS snapshots in error or pending state for 7+ days",
    },
    "ebs_snapshot_untagged": {
        "enabled": True,
        "min_untagged_age_days": 30,
        "description": "EBS snapshots with no tags (likely abandoned, 30+ days old)",
    },
    "ebs_snapshot_excessive_retention": {
        "enabled": True,
        "nonprod_max_days": 90,
        "nonprod_env_tags": ["Environment", "Env", "Stage"],
        "nonprod_env_values": ["dev", "development", "test", "testing", "stage", "staging", "qa"],
        "description": "EBS snapshots retained too long in non-production environments (>90 days)",
    },
    "ebs_snapshot_duplicate": {
        "enabled": True,
        "duplicate_window_hours": 1,
        "description": "Duplicate EBS snapshots (same volume within 1 hour)",
    },
    "ebs_snapshot_never_restored": {
        "enabled": True,
        "min_age_days": 180,
        "description": "EBS snapshots that have never been restored (180+ days old)",
    },
    # ============================================================================
    # AWS EC2 INSTANCES - GRANULAR DETECTION (10 scenarios)
    # ============================================================================
    "ec2_instance_stopped": {
        "enabled": True,
        "min_stopped_days": 30,
        "confidence_threshold_days": 60,
        "description": "EC2 instances that have been stopped for 30+ days",
    },
    "ec2_instance_idle_running": {
        "enabled": True,
        "cpu_threshold_percent": 5.0,
        "network_threshold_bytes": 1_000_000,
        "min_idle_days": 7,
        "idle_confidence_threshold_days": 30,
        "description": "Running EC2 instances with very low CPU (<5%) and minimal network activity",
    },
    "ec2_instance_oversized": {
        "enabled": True,
        "oversized_cpu_threshold": 30.0,
        "oversized_lookback_days": 30,
        "oversized_min_instance_size": "xlarge",
        "description": "Over-provisioned EC2 instances (CPU <30% for xlarge+ instances)",
    },
    "ec2_instance_old_generation": {
        "enabled": True,
        "old_generations": ["t2", "m4", "c4", "r4", "i3", "x1", "p2", "g3"],
        "generation_mapping": {
            "t2": "t3", "m4": "m5", "c4": "c5", "r4": "r5",
            "i3": "i3en", "x1": "x2idn", "p2": "p3", "g3": "g4dn"
        },
        "description": "EC2 instances using obsolete instance types (t2, m4, c4, r4, etc.)",
    },
    "ec2_instance_burstable_credit_waste": {
        "enabled": True,
        "burstable_credit_threshold": 0.9,
        "burstable_lookback_days": 30,
        "detect_unlimited_charges": True,
        "description": "T2/T3/T4 instances with unused CPU credits (>90% balance)",
    },
    "ec2_instance_dev_test_24_7": {
        "enabled": True,
        "nonprod_env_tags": ["Environment", "Env", "Stage"],
        "nonprod_env_values": ["dev", "development", "test", "testing", "stage", "staging", "qa", "sandbox"],
        "nonprod_min_age_days": 7,
        "description": "Non-production EC2 instances running 24/7 (dev/test/staging)",
    },
    "ec2_instance_untagged": {
        "enabled": True,
        "untagged_min_age_days": 30,
        "description": "EC2 instances without any tags (likely orphaned, 30+ days old)",
    },
    "ec2_instance_right_sizing_opportunity": {
        "enabled": True,
        "right_sizing_cpu_threshold": 40.0,
        "right_sizing_max_cpu_threshold": 75.0,
        "right_sizing_lookback_days": 30,
        "description": "EC2 instances with right-sizing opportunities (CPU consistently <40%)",
    },
    "ec2_instance_spot_eligible": {
        "enabled": True,
        "spot_cpu_variance_threshold": 20.0,
        "spot_min_uptime_days": 7,
        "spot_excluded_types": ["database", "cache", "queue"],
        "description": "EC2 instances eligible for Spot pricing (stable workload, CPU variance <20%)",
    },
    "ec2_instance_scheduled_unused": {
        "enabled": True,
        "business_hours_start": 9,
        "business_hours_end": 18,
        "business_days": [0, 1, 2, 3, 4],
        "scheduled_cpu_threshold": 10.0,
        "scheduled_lookback_days": 14,
        "description": "EC2 instances only used during business hours (candidate for scheduling)",
    },
    # Azure NAT Gateway - 10 Waste Detection Scenarios
    "nat_gateway_no_subnet": {
        "enabled": True,
        "min_age_days": 7,
        "description": "Azure NAT Gateways without any subnets attached ($32.40/month waste)",
    },
    "nat_gateway_never_used": {
        "enabled": True,
        "min_age_days": 7,
        "description": "Azure NAT Gateways with subnets but no VMs using them ($32.40/month waste)",
    },
    "nat_gateway_no_public_ip": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Azure NAT Gateways without Public IP addresses attached ($32.40/month waste)",
    },
    "nat_gateway_single_vm": {
        "enabled": True,
        "min_age_days": 14,
        "description": "Azure NAT Gateways used by only a single VM - Standard Public IP more cost-effective ($28.75/month savings)",
    },
    "nat_gateway_redundant": {
        "enabled": True,
        "min_age_days": 14,
        "description": "Multiple NAT Gateways in same VNet - typically only one needed ($32.40/month per redundant gateway)",
    },
    "nat_gateway_dev_test_always_on": {
        "enabled": True,
        "min_age_days": 7,
        "business_hours_per_week": 40,  # 8 hours/day × 5 days/week
        "description": "Dev/Test NAT Gateways running 24/7 instead of business hours only ($24.70/month savings)",
    },
    "nat_gateway_unnecessary_zones": {
        "enabled": True,
        "min_age_days": 14,
        "description": "Multi-zone NAT Gateways when VMs use single zone ($0.50/month savings)",
    },
    "nat_gateway_no_traffic": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 30,
        "description": "NAT Gateways with zero traffic over 30 days (Azure Monitor metrics) ($32.40/month waste)",
    },
    "nat_gateway_very_low_traffic": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "max_gb_per_month": 10,  # < 10 GB/month = use Public IP instead
        "description": "NAT Gateways with very low traffic (<10 GB/month) - Standard Public IP more cost-effective ($28-29/month savings)",
    },
    "nat_gateway_private_link_alternative": {
        "enabled": True,
        "min_age_days": 30,
        "description": "NAT Gateways for Azure services traffic - Private Link/Service Endpoints eliminate need ($32.40/month savings)",
    },
    # AWS NAT Gateway - 10 Waste Detection Scenarios (Phase 1: 7 scenarios, Phase 2: 3 scenarios)
    "nat_gateway": {
        "enabled": True,
        "min_age_days": 7,  # Minimum age before flagging (avoid false positives during setup)
        "confidence_threshold_days": 30,  # High confidence after 30 days
        "critical_age_days": 90,  # Critical alert after 90 days unused

        # Scenario 1: No route tables reference
        "detect_no_routes": True,  # Detect NAT GW not referenced in any route table

        # Scenario 2 & 7: Traffic-based detection
        "max_bytes_30d": 1_000_000,  # < 1 MB = zero traffic (Scenario 2)
        "low_traffic_threshold_gb": 10.0,  # < 10 GB/month = low traffic (Scenario 7)

        # Scenario 3: Routes not associated with subnets
        "detect_unassociated_routes": True,  # Route tables without subnet associations

        # Scenario 4: VPC without Internet Gateway
        "detect_no_igw": True,  # NAT GW in VPC without IGW (broken config)

        # Scenario 5: NAT Gateway in public subnet (Phase 1 - NEW)
        "detect_public_subnet": True,  # NAT GW in subnet with route to IGW

        # Scenario 6: Redundant NAT Gateways in same AZ (Phase 1 - NEW)
        "detect_redundant_same_az": True,  # Multiple NAT GW in same VPC+AZ

        # Scenario 8: VPC Endpoint candidates (simplified MVP version without VPC Flow Logs)
        "detect_vpc_endpoint_candidates": True,  # Recommend VPC Endpoints for S3/DynamoDB
        "vpc_endpoint_traffic_threshold_gb": 50.0,  # Only recommend if traffic <50 GB (low enough for savings)
        "detect_missing_s3_endpoint": True,  # Flag if S3 VPC Endpoint missing
        "detect_missing_dynamodb_endpoint": True,  # Flag if DynamoDB VPC Endpoint missing

        # Scenario 9: Dev/Test unused hours (CloudWatch hourly pattern)
        "detect_dev_test_unused_hours": True,  # Analyze hourly traffic patterns for dev/test NAT GW
        "business_hours_start": 8,  # 8 AM
        "business_hours_end": 18,  # 6 PM
        "business_days": [0, 1, 2, 3, 4],  # Monday-Friday (0=Monday)
        "business_hours_traffic_threshold": 90.0,  # >90% traffic during business hours = scheduling candidate
        "dev_test_pattern_lookback_days": 7,  # Analyze last 7 days of hourly patterns
        "nonprod_env_tags": ["Environment", "Env", "Stage"],  # Tags to check
        "nonprod_env_values": ["dev", "development", "test", "testing", "staging", "qa"],  # Non-prod values

        # Scenario 10: Obsolete after migration (CloudWatch trend analysis)
        "detect_obsolete_migration": True,  # Detect NAT GW with traffic drop >90%
        "traffic_drop_threshold_percent": 90.0,  # >90% traffic drop = likely obsolete
        "migration_baseline_days": 90,  # Compare J-90 to J-60 (baseline) vs J-7 to J-0 (current)
        "migration_min_age_days": 90,  # Only analyze NAT GW older than 90 days

        "description": "AWS NAT Gateways - 10 waste scenarios (100% coverage): no routes, zero traffic, unassociated routes, no IGW, public subnet, redundant same AZ, low traffic, VPC Endpoint candidates, dev/test business hours, obsolete after migration",
    },
    # Azure Load Balancer & Application Gateway - 10 Waste Detection Scenarios
    "load_balancer_no_backend_instances": {
        "enabled": True,
        "min_age_days": 7,
        "description": "Azure Load Balancers with no backend instances ($18.25/month Standard waste)",
    },
    "load_balancer_all_backends_unhealthy": {
        "enabled": True,
        "min_age_days": 7,
        "min_unhealthy_days": 14,
        "description": "Azure Load Balancers with 100% unhealthy backends ($18.25/month waste + service unavailable)",
    },
    "load_balancer_no_inbound_rules": {
        "enabled": True,
        "min_age_days": 14,
        "description": "Azure Load Balancers without load balancing or NAT rules ($18.25/month waste)",
    },
    "load_balancer_basic_sku_retired": {
        "enabled": True,
        "description": "Azure Load Balancers using retired Basic SKU - CRITICAL migration required (service interruption risk)",
    },
    "application_gateway_no_backend_targets": {
        "enabled": True,
        "min_age_days": 7,
        "description": "Azure Application Gateways with no backend targets ($262-323/month waste)",
    },
    "application_gateway_stopped": {
        "enabled": True,
        "min_stopped_days": 30,
        "description": "Azure Application Gateways in stopped state - cleanup recommended (no current cost)",
    },
    "load_balancer_never_used": {
        "enabled": True,
        "min_age_days": 30,
        "description": "Azure Load Balancers created but never used ($18.25/month waste)",
    },
    "load_balancer_no_traffic": {
        "enabled": True,
        "min_no_traffic_days": 30,
        "max_bytes_threshold": 1048576,  # 1 MB
        "max_packets_threshold": 1000,
        "description": "Azure Load Balancers with zero traffic over 30 days (Azure Monitor metrics) ($18.25/month waste)",
    },
    "application_gateway_no_requests": {
        "enabled": True,
        "min_no_requests_days": 30,
        "max_requests_threshold": 100,
        "description": "Azure Application Gateways with zero HTTP requests over 30 days (Azure Monitor) ($262-323/month waste)",
    },
    "application_gateway_underutilized": {
        "enabled": True,
        "min_underutilized_days": 30,
        "max_utilization_percent": 5.0,
        "min_requests_per_day": 1000,
        "description": "Azure Application Gateways severely underutilized (<5% capacity) - downgrade recommended ($200-260/month savings)",
    },
    "load_balancer": {
        "enabled": True,
        "require_zero_healthy_targets": True,
        "min_age_days": 7,
        "confidence_threshold_days": 30,
        "critical_age_days": 90,  # Critical alert after 90 days with no backends

        # Scenarios 1-7 (Phase 1 - Basic detection)
        "detect_no_listeners": True,  # Scenario 1: LB without listeners
        "detect_zero_requests": True,  # Scenario 5: LB with no requests (CloudWatch)
        "min_requests_30d": 100,  # Minimum requests in 30 days (ALB/CLB)
        "detect_no_target_groups": True,  # Scenario 2: LB without any target groups
        "detect_never_used": True,  # Scenario 4: LB never used since creation
        "never_used_min_age_days": 30,  # Min age to consider "never used"
        "detect_unhealthy_long_term": True,  # Scenario 6: LB with all unhealthy targets >90d
        "unhealthy_long_term_days": 90,  # Days to consider long-term unhealthy
        "detect_sg_blocks_traffic": True,  # Scenario 7: LB with SG blocking all traffic

        # Scenario 8: Cross-zone load balancing disabled (Phase 2)
        "detect_cross_zone_disabled": True,  # Detect LB with cross-zone disabled + multi-AZ targets
        "cross_zone_data_transfer_threshold_gb": 10.0,  # Only flag if >10 GB/month data transfer

        # Scenario 9: Idle connection patterns (Phase 2)
        "detect_idle_patterns": True,  # Detect business-hours-only traffic patterns
        "idle_pattern_lookback_days": 7,  # Analyze last 7 days hourly patterns
        "business_hours_start": 9,  # 9 AM
        "business_hours_end": 18,  # 6 PM
        "business_hours_days": [0, 1, 2, 3, 4],  # Monday-Friday (0=Monday)
        "business_hours_traffic_threshold": 80.0,  # >80% traffic during business hours

        # Scenario 10: CLB migration opportunity (Phase 2)
        "detect_clb_migration": True,  # Recommend migration from CLB to ALB/NLB
        "clb_migration_min_age_days": 180,  # Only recommend for CLB >180 days old

        "description": "Load balancers - 10 waste scenarios (100% coverage): no listeners, no target groups, zero healthy targets, never used, low traffic, unhealthy long-term, SG blocks traffic, cross-zone disabled, idle patterns, CLB migration",
    },
    "rds_instance": {
        "enabled": True,
        "min_stopped_days": 7,  # RDS auto-starts after 7 days
        "confidence_threshold_days": 14,
        "critical_age_days": 30,  # Critical after 30+ days stopped

        # Scenarios 1-5 (Phase 1 - Basic detection)
        # Scenario 1: Stopped long-term
        # (Uses min_stopped_days, confidence_threshold_days, critical_age_days)

        # Scenario 2: Idle running instances detection
        "detect_idle_running": True,  # Detect running instances with 0 connections
        "min_idle_days": 7,  # Running with 0 connections for 7+ days
        "idle_confidence_threshold_days": 14,  # High confidence after 14 days

        # Scenario 3: Zero I/O detection
        "detect_zero_io": True,  # Detect instances with no read/write operations
        "min_zero_io_days": 7,  # No I/O for 7+ days

        # Scenario 4: Never connected detection
        "detect_never_connected": True,  # Detect instances never connected since creation
        "never_connected_min_age_days": 7,  # Min age to consider "never connected"

        # Scenario 5: No backups detection
        "detect_no_backups": True,  # Detect instances without automated backups
        "no_backups_min_age_days": 30,  # Min age for no-backup detection

        # Scenarios 6-10 (Phase 2 - Advanced detection)
        # Scenario 6: Over-provisioned (CPU <20%)
        "detect_over_provisioned": True,  # Detect instances with low CPU utilization
        "cpu_threshold_percent": 20.0,  # CPU <20% = over-provisioned
        "cpu_lookback_days": 30,  # Analyze last 30 days of CPU metrics
        "min_age_for_cpu_analysis": 7,  # Min age before analyzing CPU (allow ramp-up)

        # Scenario 7: Old generation instance types
        "detect_old_generation": True,  # Detect db.t2/m4/r4 instance types
        "old_generation_types": ["t2", "m4", "r4"],  # Generations to flag
        "old_generation_savings_percent": 15.0,  # Estimated savings from migration

        # Scenario 8: Storage over-provisioned (>80% free)
        "detect_storage_over_provisioned": True,  # Detect storage with >80% free space
        "free_storage_threshold_percent": 80.0,  # >80% free = over-provisioned
        "storage_lookback_days": 7,  # Analyze last 7 days of storage metrics
        "min_allocated_storage_gb": 100,  # Only flag if allocated >100GB (avoid small DBs)

        # Scenario 9: Multi-AZ waste (dev/test with Multi-AZ)
        "detect_multi_az_waste": True,  # Detect Multi-AZ on non-production databases
        "multi_az_waste_tag_key": "Environment",  # Tag key to check
        "multi_az_waste_tag_values": ["dev", "test", "staging", "development"],  # Non-prod values
        "multi_az_waste_connections_threshold": 5.0,  # <5 avg connections = likely non-prod

        # Scenario 10: Dev/Test running 24/7
        "detect_dev_test_24_7": True,  # Detect dev/test databases running 24/7
        "dev_test_tag_key": "Environment",  # Tag key to check
        "dev_test_tag_values": ["dev", "test", "staging", "development"],  # Dev/test values
        "dev_test_name_patterns": ["dev-", "test-", "staging-", "dev_", "test_", "staging_"],  # Name patterns
        "business_hours_start": 9,  # 9 AM
        "business_hours_end": 18,  # 6 PM
        "business_days": [0, 1, 2, 3, 4],  # Monday-Friday (0=Monday)
        "dev_test_connections_lookback_days": 7,  # Analyze last 7 days

        "description": "RDS instances - 10 waste scenarios (100% coverage): stopped long-term, idle running, zero I/O, never connected, no backups, over-provisioned CPU, old generation, storage over-provisioned, Multi-AZ waste, dev/test 24/7",
    },
    # TOP 15 high-cost idle resources
    "fsx_file_system": {
        "enabled": True,
        "min_age_days": 3,  # Ignore file systems created in last 3 days
        "confidence_threshold_days": 30,  # High confidence after 30 days
        # Scenario 1: Completely inactive (0 read/write transfers)
        "detect_inactive": True,
        "inactive_lookback_days": 30,  # Check last 30 days for activity
        # Scenario 2: Over-provisioned storage (<10% storage used)
        "detect_over_provisioned_storage": True,
        "storage_usage_threshold_percent": 10.0,  # < 10% storage used = over-provisioned
        "storage_lookback_days": 7,  # Check last 7 days of storage metrics
        # Scenario 3: Over-provisioned throughput (<10% throughput utilized)
        "detect_over_provisioned_throughput": True,
        "throughput_utilization_threshold_percent": 10.0,  # < 10% throughput = over-provisioned
        "throughput_lookback_days": 7,  # Check last 7 days of throughput metrics
        # Scenario 4: Excessive backup retention (orphaned backups)
        "detect_excessive_backups": True,
        "max_backup_retention_days": 30,  # Backups > 30 days = excessive
        "detect_orphaned_backups": True,  # Detect backups with deleted source file system
        # Scenario 5: Unused file shares (Windows: 0 SMB connections)
        "detect_unused_file_shares": True,  # FSx Windows only
        "min_zero_connections_days": 7,  # 0 SMB connections for 7+ days
        # Scenario 6: Low IOPS utilization (<10% IOPS used)
        "detect_low_iops_utilization": True,  # Windows/ONTAP only
        "iops_utilization_threshold_percent": 10.0,  # < 10% IOPS utilized
        "iops_lookback_days": 7,  # Check last 7 days
        # Scenario 7: Multi-AZ overkill (Multi-AZ in dev/test environments)
        "detect_multi_az_overkill": True,  # Detect Multi-AZ when Single-AZ sufficient
        "multi_az_tag_key": "Environment",  # Tag key to check (e.g., "dev", "test")
        "multi_az_tag_values": ["dev", "test", "development", "testing"],  # Tag values indicating non-prod
        # Scenario 8: Wrong storage type (SSD for archive workloads)
        "detect_ssd_for_archive": True,  # Windows only (HDD available)
        "archive_throughput_threshold_mbps": 8.0,  # < 8 MB/s avg throughput = archive workload
        "description": "FSx file systems: inactive, over-provisioned storage/throughput, excessive backups, unused file shares (Windows), low IOPS, Multi-AZ overkill, wrong storage type",
    },
    "neptune_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "Neptune clusters with no active connections",
    },
    "msk_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "MSK clusters with no data traffic",
    },
    "eks_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "critical_age_days": 30,  # Critical after 30+ days unused

        # Scenarios 1-5 (Phase 1 - Basic detection)
        # Scenario 1: No worker nodes detection
        "detect_no_nodes": True,  # Detect clusters with 0 nodes

        # Scenario 2: Unhealthy nodes detection
        "detect_unhealthy_nodes": True,  # Detect clusters with all nodes unhealthy
        "min_unhealthy_days": 7,  # Nodes unhealthy for 7+ days

        # Scenario 3: Low utilization detection
        "detect_low_utilization": True,  # Detect clusters with low CPU on all nodes
        "cpu_threshold_percent": 5.0,  # Average CPU < 5% = idle/abandoned
        "min_idle_days": 7,  # Low utilization for 7+ days
        "idle_lookback_days": 7,  # CloudWatch lookback period

        # Scenario 4: Fargate detection
        "detect_fargate_no_profiles": True,  # Detect Fargate-only clusters with no profiles

        # Scenario 5: Version detection
        "detect_outdated_version": True,  # Detect outdated Kubernetes versions
        "min_supported_minor_versions": 3,  # Min 3 versions behind latest (e.g., 1.25 if latest is 1.28)

        # Scenarios 6-10 (Phase 2 - Advanced detection)
        # Scenario 6: Over-provisioned nodes (CPU <20%)
        "detect_over_provisioned_nodes": True,  # Detect nodes with low CPU utilization (right-sizing)
        "cpu_over_provisioned_threshold": 20.0,  # Average CPU < 20% = over-provisioned
        "cpu_lookback_days": 30,  # Analyze last 30 days of CPU metrics
        "min_age_for_cpu_analysis": 7,  # Min age before analyzing CPU (allow ramp-up)

        # Scenario 7: Old generation instance types
        "detect_old_generation_nodes": True,  # Detect t2/m4/c4/r4 instance types
        "old_generation_types": ["t2", "m4", "c4", "r4"],  # Generations to flag
        "old_generation_savings_percent": 15.0,  # Estimated savings from migration

        # Scenario 8: Dev/Test clusters running 24/7
        "detect_dev_test_24_7": True,  # Detect dev/test clusters running 24/7
        "dev_test_tag_key": "Environment",  # Tag key to check
        "dev_test_tag_values": ["dev", "test", "staging", "development"],  # Dev/test values
        "dev_test_name_patterns": ["dev-", "test-", "staging-", "dev_", "test_", "staging_"],  # Name patterns
        "business_hours_start": 9,  # 9 AM
        "business_hours_end": 18,  # 6 PM
        "business_days": [0, 1, 2, 3, 4],  # Monday-Friday (0=Monday)

        # Scenario 9: 100% On-Demand nodes (Spot instances not used)
        "detect_spot_not_used": True,  # Detect clusters with 100% on-demand nodes
        "spot_mix_percentage_recommended": 60.0,  # Recommended % of Spot instances
        "min_nodes_for_spot": 3,  # Min nodes before recommending Spot (avoid 1-2 node clusters)

        # Scenario 10: Fargate cost vs EC2 analysis
        "detect_fargate_cost_vs_ec2": True,  # Detect Fargate when EC2 would be cheaper
        "fargate_pod_count_threshold": 15,  # >15 constant pods → EC2 likely cheaper
        "fargate_break_even_pods": 10,  # Break-even point for Fargate vs EC2

        "description": "EKS clusters - 10 waste scenarios (100% coverage): no nodes, unhealthy nodes, low CPU (<5%), Fargate misconfigured, outdated K8s, over-provisioned (<20%), old generation, dev/test 24/7, no Spot instances, Fargate vs EC2 mismatch",
    },
    "sagemaker_endpoint": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "SageMaker endpoints with no invocations",
    },
    "redshift_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "Redshift clusters with no database connections",
    },
    "elasticache_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        # PRIORITY 1: Zero cache hits
        "detect_zero_cache_hits": True,
        "zero_hits_lookback_days": 7,
        # PRIORITY 2: Low hit rate
        "detect_low_hit_rate": True,
        "hit_rate_threshold": 50.0,  # < 50% = inefficient cache
        "critical_hit_rate": 10.0,  # < 10% = useless cache
        "hit_rate_lookback_days": 7,
        # PRIORITY 3: No connections
        "detect_no_connections": True,
        "no_connections_lookback_days": 7,
        # PRIORITY 4: Over-provisioned memory
        "detect_over_provisioned_memory": True,
        "memory_usage_threshold": 20.0,  # < 20% memory used = over-provisioned
        "memory_lookback_days": 7,
        "description": "ElastiCache clusters: zero cache hits, low hit rate, no connections, or over-provisioned memory",
    },
    "vpn_connection": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 30,
        "description": "VPN connections with no data transfer",
    },
    "transit_gateway_attachment": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 30,
        "description": "Transit Gateway attachments with no traffic",
    },
    "opensearch_domain": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "OpenSearch domains with no search requests",
    },
    "global_accelerator": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "Global Accelerators with no endpoints",
    },
    "kinesis_stream": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        # Scenario 1: Completely inactive (0 writes, 0 reads)
        "detect_inactive": True,
        "inactive_lookback_days": 7,
        # Scenario 2: Written but never read
        "detect_written_not_read": True,
        "written_not_read_lookback_days": 7,
        # Scenario 3: Under-utilized (< 1% capacity)
        "detect_underutilized": True,
        "utilization_threshold_percent": 1.0,
        "underutilized_lookback_days": 7,
        # Scenario 4: Excessive retention
        "detect_excessive_retention": True,
        "max_iterator_age_ms": 60000,  # 1 minute
        # Scenario 5: Unused Enhanced Fan-Out
        "detect_unused_enhanced_fanout": True,
        # Scenario 6: Over-provisioned shards
        "detect_overprovisioned": True,
        "overprovisioning_ratio": 10.0,
        "description": "Kinesis streams: inactive, under-utilized, excessive retention, or orphaned consumers",
    },
    "vpc_endpoint": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "VPC endpoints with no network interfaces",
    },
    "documentdb_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "confidence_threshold_days": 7,
        "description": "DocumentDB clusters with no database connections",
    },
    "s3_bucket": {
        "enabled": True,
        "min_bucket_age_days": 1,  # TEMPORAIRE: Minimum bucket age before flagging (ORIGINAL: 90)
        "confidence_threshold_days": 180,

        # Scenarios 1-4 (Phase 1 - Basic detection)
        # Scenario 1: Empty bucket detection
        "detect_empty": True,  # Detect buckets with 0 objects

        # Scenario 2: Old objects detection
        "detect_old_objects": True,  # Detect buckets where ALL objects are very old
        "object_age_threshold_days": 1,  # TEMPORAIRE: All objects > 1 days old (ORIGINAL: 365)

        # Scenario 3: Incomplete multipart uploads detection
        "detect_multipart_uploads": True,  # Detect incomplete multipart uploads
        "multipart_age_days": 1,  # TEMPORAIRE: Incomplete uploads > 1 days old (ORIGINAL: 30)

        # Scenario 4: No lifecycle policy detection
        "detect_no_lifecycle": True,  # Detect buckets without lifecycle policies + old objects
        "lifecycle_age_threshold_days": 1,  # TEMPORAIRE: Buckets with objects > 1 days + no lifecycle (ORIGINAL: 180)

        # Scenarios 5-10 (Phase 2 - Advanced detection)
        # Scenario 5: Wrong storage class (Standard vs IA/Glacier)
        "detect_wrong_storage_class": True,  # Detect objects in Standard that should be in IA/Glacier
        "min_object_age_for_ia": 30,  # Objects > 30 days eligible for Standard-IA
        "access_threshold_per_month": 1.0,  # <1 access/month → recommend IA
        "cloudwatch_lookback_days": 90,  # Analyze last 90 days of access patterns

        # Scenario 6: Excessive versions (10+ versions/object)
        "detect_excessive_versions": True,  # Detect buckets with excessive versioning
        "version_threshold_per_object": 10,  # >10 versions per object = excessive
        "min_versions_bucket_age_days": 90,  # Only check buckets older than 90 days

        # Scenario 7: Intelligent-Tiering opportunity (>500GB)
        "detect_intelligent_tiering_opportunity": True,  # Detect large buckets without Intelligent-Tiering
        "intelligent_tiering_min_size_gb": 500.0,  # Buckets >500GB should use Intelligent-Tiering
        "access_pattern_lookback_days": 90,  # Analyze access patterns over 90 days

        # Scenario 8: Transfer Acceleration unused
        "detect_transfer_acceleration_unused": True,  # Detect Transfer Acceleration enabled but unused
        "transfer_accel_min_days_enabled": 30,  # Min days enabled before flagging
        "transfer_accel_min_usage_bytes": 1048576,  # Min 1MB usage to consider "used" (1024*1024)

        # Scenario 9: Replication unused (30 days no activity)
        "detect_replication_unused": True,  # Detect Cross-Region Replication without activity
        "replication_no_activity_days": 30,  # No replication for 30 days
        "replication_min_age_days": 30,  # Min days since replication enabled

        # Scenario 10: Glacier never retrieved (>1 year)
        "detect_glacier_never_retrieved": True,  # Detect Glacier objects never retrieved
        "glacier_min_age_days": 365,  # Objects in Glacier >365 days
        "glacier_retrieval_lookback_days": 365,  # Check last 365 days for retrieval requests

        "description": "S3 buckets - 10 waste scenarios (100% coverage): empty, old objects, incomplete multipart, no lifecycle, wrong storage class, excessive versions, no Intelligent-Tiering, Transfer Acceleration unused, Replication unused, Glacier never retrieved",
    },
    "lambda_function": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging as orphan
        "confidence_threshold_days": 60,  # High confidence after 60 days
        "critical_age_days": 180,  # Critical alert after 180 days
        # Provisioned concurrency detection (HIGHEST PRIORITY - very expensive)
        "detect_unused_provisioned_concurrency": True,  # Detect provisioned concurrency with 0 usage
        "provisioned_min_age_days": 30,  # Min days with provisioned concurrency unused
        "provisioned_critical_days": 90,  # Critical after 90 days unused
        "provisioned_utilization_threshold": 1.0,  # < 1% utilization = unused (0.01 = 1%)
        # Never invoked detection
        "detect_never_invoked": True,  # Detect functions never invoked since creation
        "never_invoked_min_age_days": 30,  # Min age to consider "never invoked"
        "never_invoked_confidence_days": 60,  # High confidence after 60 days
        # Zero invocations detection
        "detect_zero_invocations": True,  # Detect functions with 0 invocations in lookback period
        "zero_invocations_lookback_days": 90,  # Check last 90 days
        "zero_invocations_confidence_days": 180,  # High confidence after 180 days
        # Failed invocations detection (100% errors = dead function)
        "detect_all_failures": True,  # Detect functions with 100% error rate
        "failure_rate_threshold": 95.0,  # > 95% errors = dead function
        "min_invocations_for_failure_check": 10,  # Minimum invocations to avoid false positives
        "failure_lookback_days": 30,  # Check last 30 days

        # Scenarios 5-10 (Phase 2 - Advanced detection)
        # Scenario 5: Over-provisioned memory (>50% unused)
        "detect_over_provisioned_memory": True,  # Detect memory over-provisioning
        "memory_usage_threshold": 50.0,  # <50% memory utilization = over-provisioned
        "min_invocations_for_memory_check": 100,  # Minimum invocations to analyze memory
        "memory_lookback_days": 30,  # Check last 30 days of memory usage

        # Scenario 6: Timeout too high vs actual duration
        "detect_timeout_too_high": True,  # Detect excessive timeout configuration
        "timeout_ratio_threshold": 10.0,  # Timeout > 10× actual duration = excessive
        "min_avg_duration_ms": 500,  # Minimum average duration to check (500ms)
        "timeout_lookback_days": 30,  # Check last 30 days of duration

        # Scenario 7: Old/deprecated runtime
        "detect_old_deprecated_runtime": True,  # Detect deprecated or EOL runtimes
        "deprecated_runtimes": [
            # Python deprecated
            "python2.7", "python3.6", "python3.7",
            # Node.js deprecated
            "nodejs", "nodejs4.3", "nodejs4.3-edge", "nodejs6.10", "nodejs8.10", "nodejs10.x", "nodejs12.x",
            # Ruby deprecated
            "ruby2.5", "ruby2.7",
            # Java deprecated
            "java8",
            # .NET deprecated
            "dotnetcore2.0", "dotnetcore2.1", "dotnetcore3.1",
            # Go deprecated
            "go1.x"
        ],
        "deprecated_runtime_confidence": "high",  # All deprecated runtimes = high confidence

        # Scenario 8: Excessive cold starts (>20% of invocations)
        "detect_excessive_cold_starts": True,  # Detect high cold start rate
        "cold_start_threshold_pct": 20.0,  # >20% cold starts = excessive
        "cold_start_lookback_days": 30,  # Check last 30 days
        "min_invocations_for_cold_start_check": 100,  # Need sufficient invocations

        # Scenario 9: Excessive duration (p99/p50 ratio >5× or p99 >10s)
        "detect_excessive_duration": True,  # Detect inefficient code patterns
        "duration_p99_p50_ratio": 5.0,  # p99 > 5× p50 = inefficient
        "max_duration_threshold_ms": 10000,  # p99 > 10,000ms = excessive
        "min_invocations_for_duration_check": 100,  # Need sufficient data
        "duration_lookback_days": 30,  # Check last 30 days

        # Scenario 10: Reserved concurrency unused (<20% utilization)
        "detect_reserved_concurrency_unused": True,  # Detect unused reserved capacity
        "reserved_utilization_threshold": 20.0,  # <20% utilization = unused
        "min_reserved_units": 10,  # Only check if ≥10 units reserved
        "reserved_lookback_days": 30,  # Check last 30 days

        "description": "Lambda functions - 10 waste scenarios (100% coverage): unused provisioned concurrency, never invoked, zero invocations, 100% failures, over-provisioned memory, timeout too high, deprecated runtime, excessive cold starts, excessive duration, reserved concurrency unused",
    },
    "dynamodb_table": {
        "enabled": True,
        "min_age_days": 7,  # Ignore tables created in last 7 days
        "confidence_threshold_days": 30,  # High confidence after 30 days
        "critical_age_days": 90,  # Critical alert after 90 days
        # PRIORITY 1: Over-provisioned capacity (VERY EXPENSIVE)
        "detect_over_provisioned": True,  # Detect tables with unused provisioned capacity
        "provisioned_utilization_threshold": 10.0,  # < 10% utilization = waste
        "provisioned_lookback_days": 7,  # Check last 7 days of usage
        # PRIORITY 2: Unused Global Secondary Indexes
        "detect_unused_gsi": True,  # Detect GSI never queried
        "gsi_lookback_days": 14,  # GSI unused for 14+ days
        # PRIORITY 3: Never used tables (Provisioned mode)
        "detect_never_used_provisioned": True,  # Detect provisioned tables with 0 usage
        "never_used_min_age_days": 30,  # Min age to consider "never used"
        # PRIORITY 4: Never used tables (On-Demand mode)
        "detect_never_used_ondemand": True,  # Detect on-demand tables with 0 usage
        "ondemand_lookback_days": 60,  # Check last 60 days
        # PRIORITY 5: Empty tables
        "detect_empty_tables": True,  # Detect tables with 0 items
        "empty_table_min_age_days": 90,  # Empty for 90+ days

        # Scenarios 6-10 (Phase 2 - Advanced detection)
        # Scenario 6: PITR enabled but never used
        "detect_pitr_unused": True,  # Detect PITR enabled without restore history
        "pitr_min_age_days": 30,  # PITR enabled for 30+ days without use
        "pitr_cost_per_gb": 0.20,  # $0.20/GB/month for continuous backups

        # Scenario 7: Global Tables replication unused
        "detect_global_tables_unused": True,  # Detect replica regions with 0 traffic
        "replica_min_age_days": 30,  # Replica active for 30+ days
        "replica_traffic_threshold_pct": 1.0,  # <1% traffic in replica = unused

        # Scenario 8: DynamoDB Streams without consumers
        "detect_streams_no_consumers": True,  # Detect Streams enabled without Lambda/Kinesis consumers
        "streams_min_age_days": 14,  # Streams enabled for 14+ days
        "check_lambda_triggers": True,  # Check for Lambda event source mappings
        "check_kinesis_consumers": True,  # Check for Kinesis Data Streams consumers

        # Scenario 9: TTL disabled on temporal data
        "detect_ttl_disabled_temporal": True,  # Detect tables with temporal data without TTL
        "temporal_data_keywords": [  # Table name patterns indicating temporal data
            "session", "sessions", "cache", "token", "tokens", "otp",
            "log", "logs", "event", "events", "temp", "temporary"
        ],
        "item_growth_rate_threshold": 10.0,  # >10% monthly growth = potential temporal data

        # Scenario 10: Wrong billing mode (Provisioned vs On-Demand mismatch)
        "detect_wrong_billing_mode": True,  # Detect suboptimal billing mode
        "provisioned_utilization_threshold_low": 30.0,  # <30% utilization = should be On-Demand
        "ondemand_consistency_threshold": 70.0,  # >70% consistent traffic = should be Provisioned

        "description": "DynamoDB tables - 10 waste scenarios (100% coverage): over-provisioned capacity, unused GSI, never used (provisioned/on-demand), empty tables, unused PITR, unused Global Tables replication, Streams without consumers, missing TTL on temporal data, wrong billing mode",
    },
    "fargate_task": {
        "enabled": True,
        "min_age_days": 7,  # Ignore tasks created in last 7 days
        "confidence_threshold_days": 30,  # High confidence after 30 days
        "critical_age_days": 90,  # Critical alert after 90 days

        # Phase 1 - Basic detection (5 scenarios)
        # Scenario 1: Stopped tasks never cleaned up
        "detect_stopped_tasks": True,  # Detect STOPPED tasks polluting namespace
        "stopped_tasks_min_age_days": 30,  # Flag if stopped >30 days

        # Scenario 2: Idle tasks (running but 0 traffic)
        "detect_idle_tasks": True,  # Detect tasks running with 0 network traffic
        "idle_traffic_lookback_days": 7,  # Check last 7 days of traffic
        "network_bytes_threshold": 1000,  # <1KB total = idle (essentially 0)

        # Scenario 3: Over-provisioned CPU/Memory
        "detect_over_provisioned": True,  # Detect low CPU/Memory utilization
        "cpu_threshold_pct": 10.0,  # <10% CPU utilization = over-provisioned
        "memory_threshold_pct": 10.0,  # <10% Memory utilization = over-provisioned
        "utilization_lookback_days": 30,  # Check last 30 days

        # Scenario 4: Inactive services (desired count = 0)
        "detect_inactive_services": True,  # Detect ECS services with 0 desired tasks
        "inactive_min_age_days": 90,  # Inactive for 90+ days
        "desired_count_check": 0,  # Desired count = 0

        # Scenario 5: No Fargate Spot usage (100% On-Demand)
        "detect_no_spot": True,  # Detect services not using Fargate Spot
        "spot_usage_threshold_pct": 0.0,  # 0% Spot usage = waste
        "recommend_spot_pct": 70.0,  # Recommend 70% Spot for savings

        # Phase 2 - Advanced detection (5 scenarios)
        # Scenario 6: Excessive CloudWatch Logs retention
        "detect_excessive_logs": True,  # Detect log groups with excessive retention
        "log_retention_threshold_days": 90,  # >90 days retention questionable

        # Scenario 7: EC2 opportunity (24/7 workloads better on EC2)
        "detect_ec2_opportunity": True,  # Detect 24/7 workloads better suited for EC2
        "uptime_threshold_pct": 95.0,  # >95% uptime = constant workload
        "min_running_days": 30,  # Running constantly for 30+ days

        # Scenario 8: Standalone orphaned tasks (RunTask without service)
        "detect_standalone_orphaned": True,  # Detect standalone tasks never cleaned
        "standalone_min_age_days": 14,  # Standalone for 14+ days

        # Scenario 9: Bad autoscaling configuration
        "detect_bad_autoscaling": True,  # Detect poorly configured autoscaling
        "target_utilization_min_pct": 30.0,  # Target <30% = over-scaled
        "target_utilization_max_pct": 70.0,  # Target >70% = under-scaled

        # Scenario 10: Outdated platform version
        "detect_outdated_platform": True,  # Detect tasks on old Fargate platform
        "platform_versions_behind": 2,  # >2 versions behind = outdated

        "description": "Fargate tasks - 10 waste scenarios (100% coverage): stopped tasks pollution, idle tasks (0 traffic), over-provisioned CPU/Memory, inactive services, no Fargate Spot, excessive logs retention, EC2 opportunity (24/7), standalone orphaned, bad autoscaling, outdated platform",
    },
    # ===================================
    # AZURE RESOURCES (Managed by Azure)
    # ===================================
    "managed_disk_unattached": {
        "enabled": True,
        "min_age_days": 7,  # Ignore disks created in last 7 days
        "confidence_threshold_days": 30,  # High confidence after 30 days
        "description": "Unattached Azure Managed Disks (Standard HDD/SSD, Premium SSD, Ultra SSD)",
    },
    "public_ip_unassociated": {
        "enabled": True,
        "min_age_days": 3,  # Ignore IPs allocated in last 3 days
        "confidence_threshold_days": 7,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Unassociated Azure Public IP addresses (not attached to any resource)",
    },
    "public_ip_on_stopped_resource": {
        "enabled": True,
        "min_stopped_days": 30,  # Resource stopped/deallocated for > 30 days
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Public IP addresses attached to stopped/deallocated resources (VMs, Load Balancers with no backends)",
    },
    "public_ip_dynamic_unassociated": {
        "enabled": True,
        "min_age_days": 3,  # Ignore IPs allocated in last 3 days
        "confidence_critical_days": 30,  # Critical after 30 days (anomaly - should be auto-deallocated)
        "confidence_high_days": 14,  # High confidence after 14 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Dynamic Public IPs stuck in provisioned state (anomaly - should be auto-deallocated when unassociated)",
    },
    "public_ip_unnecessary_standard_sku": {
        "enabled": True,
        "min_age_days": 7,  # Ignore IPs allocated in last 7 days
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Standard SKU Public IPs used in dev/test environments (Basic SKU would suffice until Sept 2025 retirement)",
    },
    "public_ip_unnecessary_zone_redundancy": {
        "enabled": True,
        "min_age_days": 7,  # Ignore IPs allocated in last 7 days
        "min_zones": 3,  # Flag IPs with 3+ zones
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Zone-redundant Public IPs (3+ zones) without high-availability requirements (saves $0.65/month per IP)",
    },
    "public_ip_ddos_protection_unused": {
        "enabled": True,
        "lookback_days": 90,  # Check DDoS attack history over last 90 days
        "confidence_critical_days": 180,  # Critical after 180 days (HIGH VALUE - $2,944/month + $30/IP)
        "confidence_high_days": 90,  # High confidence after 90 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "DDoS Protection Standard that has never been triggered (HIGH VALUE: $2,944/month subscription + $30/IP)",
    },
    "public_ip_on_nic_without_vm": {
        "enabled": True,
        "min_age_days": 7,  # Ignore NICs created in last 7 days
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Public IPs attached to orphaned Network Interfaces (NICs without VMs)",
    },
    "public_ip_reserved_but_unused": {
        "enabled": True,
        "min_age_days": 3,  # Ignore IPs allocated in last 3 days
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Reserved Public IPs that have never been assigned an actual IP address (misconfigured)",
    },
    "public_ip_no_traffic": {
        "enabled": True,
        "lookback_days": 30,  # Check traffic over last 30 days
        "confidence_critical_days": 90,  # Critical after 90 days of zero traffic
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Public IPs with zero network traffic (ByteCount=0, PacketCount=0) over lookback period",
    },
    "public_ip_very_low_traffic": {
        "enabled": True,
        "lookback_days": 30,  # Check traffic over last 30 days
        "traffic_threshold_gb": 1.0,  # Flag IPs with <1 GB/month traffic
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Public IPs with very low network traffic (<1 GB/month) suggesting over-provisioning",
    },
    "disk_snapshot_orphaned": {
        "enabled": True,
        "min_age_days": 90,  # Snapshots older than 90 days
        "confidence_threshold_days": 180,
        "confidence_critical_days": 180,  # Critical after 180 days
        "confidence_high_days": 90,  # High confidence after 90 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Orphaned Azure Disk Snapshots (source disk deleted)",
    },
    "managed_disk_on_stopped_vm": {
        "enabled": True,
        "min_stopped_days": 30,  # VM deallocated for > 30 days
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Managed Disks (OS + Data) attached to VMs deallocated for extended periods",
    },
    "disk_snapshot_redundant": {
        "enabled": True,
        "min_age_days": 90,  # Snapshots older than 90 days
        "max_snapshots_per_disk": 3,  # Keep only N most recent snapshots per source disk
        "confidence_threshold_days": 180,
        "confidence_critical_days": 180,  # Critical after 180 days
        "confidence_high_days": 90,  # High confidence after 90 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Redundant Disk Snapshots (>3 snapshots for same source disk)",
    },
    "disk_snapshot_very_old": {
        "enabled": True,
        "max_age_threshold": 365,
        "min_age_days": 365,
        "exclude_tags": ["keep", "permanent", "archive", "compliance", "DR"],
        "confidence_critical_days": 730,  # 2 years
        "confidence_high_days": 365,
        "confidence_medium_days": 180,
        "description": "Very old snapshots (>1 year) with accumulated costs",
    },
    "disk_snapshot_premium_source": {
        "enabled": True,
        "min_snapshot_size_gb": 1000,
        "min_age_days": 30,
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Large snapshots from Premium SSD disks (>1 TB generating high costs)",
    },
    "disk_snapshot_large_unused": {
        "enabled": True,
        "large_snapshot_threshold": 1000,
        "min_age_days": 90,
        "confidence_critical_days": 180,
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Large snapshots (>1 TB) never restored (HIGH VALUE waste)",
    },
    "disk_snapshot_full_instead_incremental": {
        "enabled": True,
        "min_snapshots_for_incremental": 2,
        "min_age_days": 30,
        "assumed_change_rate": 0.10,
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Full snapshots instead of incremental (50-90% cost savings - HIGHEST ROI)",
    },
    "disk_snapshot_excessive_retention": {
        "enabled": True,
        "max_snapshots_threshold": 50,
        "recommended_max_snapshots": 30,
        "min_age_days": 7,
        "confidence_critical_days": 180,
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Excessive snapshot retention (>50 snapshots per disk - approaching Azure 500 limit)",
    },
    "disk_snapshot_manual_without_policy": {
        "enabled": True,
        "max_manual_snapshots": 10,
        "min_age_days": 30,
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Manual snapshots without rotation policy (risk of infinite accumulation)",
    },
    "disk_snapshot_never_restored": {
        "enabled": True,
        "min_never_restored_days": 90,
        "exclude_tags": ["DR", "disaster-recovery", "archive", "compliance"],
        "confidence_high_days": 180,
        "confidence_medium_days": 90,
        "description": "Snapshots never restored since 90+ days",
    },
    "disk_snapshot_frequent_creation": {
        "enabled": True,
        "max_frequency_days": 1.0,
        "observation_period_days": 30,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Too frequent snapshot creation (>1/day - switch to weekly for 86% savings)",
    },
    "managed_disk_unnecessary_zrs": {
        "enabled": True,
        "min_age_days": 30,  # Ignore disks created in last 30 days
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Zone-Redundant Storage (ZRS) disks in dev/test environments (unnecessary redundancy)",
    },
    "managed_disk_unnecessary_cmk": {
        "enabled": True,
        "min_age_days": 30,  # Ignore disks created in last 30 days
        "compliance_tags": ["compliance", "hipaa", "pci", "sox", "gdpr", "regulated", "Compliance", "HIPAA", "PCI", "SOX", "GDPR"],
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Customer-Managed Key (CMK) encryption without compliance requirements (~8% cost overhead)",
    },
    "managed_disk_idle": {
        "enabled": True,
        "min_idle_days": 60,  # Observation period (Azure Monitor metrics)
        "max_iops_threshold": 0.1,  # Average IOPS < 0.1 = idle
        "confidence_threshold_days": 90,
        "confidence_critical_days": 120,  # Critical after 120 days idle
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Attached disks with zero I/O activity (0 read/write IOPS over observation period) - Requires Azure Monitor",
    },
    "managed_disk_unused_bursting": {
        "enabled": True,
        "min_observation_days": 30,  # Azure Monitor lookback period
        "max_burst_usage_percent": 0.01,  # < 0.01% burst credits used = unused
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Premium SSD disks with bursting enabled but never used (~15% cost overhead) - Requires Azure Monitor",
    },
    "managed_disk_overprovisioned": {
        "enabled": True,
        "min_observation_days": 30,  # Azure Monitor lookback period
        "max_utilization_percent": 30,  # < 30% IOPS/Bandwidth utilization = over-provisioned
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Premium SSD disks over-provisioned (performance tier too high for actual usage) - Requires Azure Monitor",
    },
    "managed_disk_underutilized_hdd": {
        "enabled": True,
        "min_observation_days": 30,  # Azure Monitor lookback period
        "max_iops_threshold": 100,  # Average IOPS < 100 for HDD = under-utilized
        "min_disk_size_gb": 256,  # Minimum size to consider as \"large\" HDD
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        "description": "Large Standard HDD disks under-utilized (should migrate to smaller Standard SSD) - Requires Azure Monitor",
    },
    "virtual_machine_deallocated": {
        "enabled": True,
        "min_stopped_days": 30,  # Deallocated for > 30 days
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure VMs deallocated for extended periods",
    },
    "virtual_machine_stopped_not_deallocated": {
        "enabled": True,
        "min_stopped_days": 7,  # CRITICAL - detect quickly to prevent waste
        "confidence_threshold_days": 14,
        "confidence_critical_days": 30,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure VMs stopped but NOT deallocated (paying full price while stopped) - CRITICAL waste scenario",
    },
    "virtual_machine_never_started": {
        "enabled": True,
        "min_age_days": 7,  # VMs never started after 7 days
        "confidence_threshold_days": 30,
        "confidence_critical_days": 60,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure VMs created but never started - likely test or failed deployments",
    },
    "virtual_machine_oversized_premium": {
        "enabled": True,
        "min_age_days": 30,  # Ignore recently created VMs
        "non_prod_environments": ["dev", "test", "staging", "qa", "development"],
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure VMs using Premium SSD in non-production environments - Standard SSD recommended",
    },
    "virtual_machine_untagged_orphan": {
        "enabled": True,
        "min_age_days": 30,  # Ignore recently created VMs
        "required_tags": ["owner", "project", "cost_center", "environment"],
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure VMs missing required governance tags - potentially orphaned resources",
    },
    "virtual_machine_idle": {
        "enabled": True,
        "min_idle_days": 7,  # Observation period in days
        "max_cpu_percent": 5.0,  # Azure Advisor standard: <5% CPU = idle
        "max_network_mb_per_day": 7.0,  # Azure Advisor standard: <7MB/day network traffic = idle
        "confidence_threshold_days": 14,
        "confidence_critical_days": 30,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure VMs running but completely idle (low CPU + low network) - Requires Azure Monitor",
    },
    "virtual_machine_old_generation": {
        "enabled": True,
        "min_age_days": 60,  # Only flag stable VMs (2 months old)
        "old_generations": ["v1", "v2", "_v3"],  # SKU generations to flag for upgrade
        "savings_percent": 25.0,  # Estimated savings from migrating to v4/v5
        "confidence_threshold_days": 90,
        "confidence_critical_days": 180,
        "confidence_high_days": 90,
        "confidence_medium_days": 60,
        "description": "Azure VMs using old generation SKUs (v1/v2/v3) - migrate to v4/v5 for better price-performance",
    },
    "virtual_machine_spot_convertible": {
        "enabled": True,
        "min_age_days": 30,  # Only flag stable VMs (1 month old)
        "spot_eligible_tags": ["batch", "dev", "test", "staging", "ci", "cd", "analytics", "non-critical", "development", "qa"],
        "spot_discount_percent": 75.0,  # Average Spot discount (60-90%)
        "exclude_ha_vms": True,  # Exclude high-availability production VMs
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure VMs eligible for Spot pricing (60-90% savings) - interruptible workloads (dev/test/batch)",
    },
    "virtual_machine_underutilized": {
        "enabled": True,
        "min_observation_days": 30,  # Observation period for CPU analysis
        "max_avg_cpu_percent": 20.0,  # Sustained low average CPU usage
        "max_p95_cpu_percent": 40.0,  # Even peak (p95) CPU is low
        "confidence_threshold_days": 30,
        "confidence_critical_days": 60,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure VMs consistently underutilized (rightsizing opportunity) - Requires Azure Monitor",
    },
    "virtual_machine_memory_overprovisioned": {
        "enabled": True,
        "min_observation_days": 30,  # Observation period for memory analysis
        "max_memory_percent": 30.0,  # Low memory usage threshold
        "memory_optimized_series": ["E", "M", "G"],  # Memory-optimized series to check
        "confidence_threshold_days": 30,
        "confidence_critical_days": 60,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure memory-optimized VMs (E-series) with low memory usage - Requires Azure Monitor Agent",
    },
    "azure_aks_cluster": {
        "enabled": True,
        "min_age_days": 7,  # Ignore clusters created in last 7 days
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 30,  # High confidence after 30 days
        "confidence_medium_days": 7,  # Medium confidence after 7 days
        # Scenario detection flags
        "detect_stopped": True,  # Cluster stopped but not deleted
        "detect_zero_nodes": True,  # Cluster with 0 nodes
        "detect_no_user_pods": True,  # No user pods (only kube-system)
        "detect_autoscaler_not_enabled": True,  # No autoscaling configured
        "detect_oversized_vms": True,  # VMs too large for workload
        "detect_orphaned_pvs": True,  # Orphaned PersistentVolumes
        "detect_unused_load_balancers": True,  # LoadBalancer services with 0 backends
        "detect_low_cpu": True,  # CPU <20% over 30 days
        "detect_low_memory": True,  # Memory <30% over 30 days
        "detect_dev_test_always_on": True,  # Dev/test clusters running 24/7
        # Thresholds
        "cpu_threshold": 20,  # CPU < 20% = low utilization
        "memory_threshold": 30,  # Memory < 30% = low utilization
        "monitoring_period_days": 30,  # Azure Monitor lookback period
        "description": "Azure Kubernetes Service (AKS) clusters: stopped, zero nodes, no user pods, no autoscaler, oversized VMs, orphaned PVs, unused LBs, low CPU/memory, or dev/test always on",
    },
    # ===================================
    # AZURE DATABASES (15 Scenarios)
    # ===================================
    # Azure SQL Database - 4 Scenarios
    "sql_database_stopped": {
        "enabled": True,
        "min_age_days": 30,  # Paused for > 30 days
        "confidence_threshold_days": 60,
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "exclude_system_databases": True,  # Exclude master, tempdb, model, msdb
        "description": "Azure SQL Databases paused for extended periods ($147-15,699/month waste)",
    },
    "sql_database_idle_connections": {
        "enabled": True,
        "min_age_days": 30,  # Zero connections for > 30 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_connections_threshold": 0,  # 0 connections = idle
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure SQL Databases online but with zero connections over 30 days (Azure Monitor metrics) ($147-15,699/month waste)",
    },
    "sql_database_over_provisioned_dtu": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_dtu_utilization_percent": 30.0,  # < 30% DTU utilization = over-provisioned
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure SQL Databases with DTU utilization <30% over 30 days - downgrade recommended ($118-456/month savings)",
    },
    "sql_database_serverless_not_pausing": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "min_pause_events": 0,  # 0 auto-pause events = never pausing
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure SQL Serverless databases that never auto-pause - constant billing without idle periods ($286/month waste)",
    },
    # Azure Cosmos DB - 3 Scenarios
    "cosmosdb_over_provisioned_ru": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_ru_utilization_percent": 30.0,  # < 30% RU utilization = over-provisioned
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cosmos DB with Request Units (RU) utilization <30% over 30 days - downscale recommended ($409/month savings)",
    },
    "cosmosdb_idle_containers": {
        "enabled": True,
        "min_age_days": 30,  # Zero requests for > 30 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_requests_threshold": 0,  # 0 requests = idle
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Cosmos DB containers with zero requests over 30 days (Azure Monitor metrics) ($36/month per container)",
    },
    "cosmosdb_hot_partitions_idle_others": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "hot_partition_threshold_percent": 80.0,  # > 80% RU on single partition = hot
        "idle_partitions_threshold": 2,  # ≥ 2 idle partitions = inefficient partition key
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cosmos DB with hot partitions (poor partition key design) - most RU unused ($409/month savings)",
    },
    # Azure PostgreSQL/MySQL - 4 Scenarios
    "postgres_mysql_stopped": {
        "enabled": True,
        "min_stopped_days": 7,  # Stopped for > 7 days
        "confidence_critical_days": 30,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure Database for PostgreSQL/MySQL stopped for extended periods ($15-22/month waste)",
    },
    "postgres_mysql_idle_connections": {
        "enabled": True,
        "min_age_days": 14,  # Zero connections for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_connections_threshold": 0,  # 0 connections = idle
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure PostgreSQL/MySQL with zero connections over 30 days (Azure Monitor metrics) ($150-600/month waste)",
    },
    "postgres_mysql_over_provisioned_vcores": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_cpu_utilization_percent": 20.0,  # < 20% CPU = over-provisioned
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure PostgreSQL/MySQL with vCore utilization <20% over 30 days - downgrade recommended ($300/month savings)",
    },
    "postgres_mysql_burstable_always_bursting": {
        "enabled": True,
        "min_age_days": 7,  # Stable for > 7 days
        "monitoring_days": 14,  # Azure Monitor lookback period
        "burst_usage_threshold_percent": 90.0,  # > 90% time bursting = undersized
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure PostgreSQL/MySQL Burstable tier constantly bursting (>90% time) - performance issue + potential throttling",
    },
    # Azure Synapse Analytics - 2 Scenarios
    "synapse_sql_pool_paused": {
        "enabled": True,
        "min_paused_days": 30,  # Paused for > 30 days
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Synapse SQL pools paused for extended periods - cleanup recommended ($246-983/month waste)",
    },
    "synapse_sql_pool_idle_queries": {
        "enabled": True,
        "min_age_days": 30,  # Zero queries for > 30 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_queries_threshold": 0,  # 0 queries = idle
        "confidence_critical_days": 90,  # CRITICAL - very expensive idle resource
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Synapse SQL pools with zero queries over 30 days - CRITICAL waste ($4,503-9,006/month)",
    },
    # Azure Cache for Redis - 2 Scenarios
    "redis_idle_cache": {
        "enabled": True,
        "min_age_days": 14,  # Zero connections for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_connections_threshold": 0,  # 0 connections = idle
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Cache for Redis with zero connections over 30 days (Azure Monitor metrics) ($104-1,664/month waste)",
    },
    "redis_over_sized_tier": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_memory_utilization_percent": 30.0,  # < 30% memory used = over-sized
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cache for Redis with memory utilization <30% over 30 days - downgrade tier recommended ($312-3,976/month savings)",
    },
    # ===================================
    # AZURE STORAGE ACCOUNTS (8 Scenarios Implemented)
    # ===================================
    "storage_account_never_used": {
        "enabled": True,
        "min_age_days": 30,  # Never used for > 30 days
        "confidence_critical_days": 90,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Storage Accounts never used (no containers created) - management overhead only ($0.43/month waste)",
    },
    "storage_account_empty": {
        "enabled": True,
        "min_age_days": 7,  # Minimum age before flagging
        "min_empty_days": 30,  # Empty for > 30 days
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Storage Accounts with empty containers (no data stored for 30+ days) - transaction overhead ($0.07/month waste)",
    },
    "storage_no_lifecycle_policy": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "min_size_threshold": 100,  # Only check if >= 100 GB
        "confidence_critical_days": 90,
        "confidence_high_days": 30,
        "description": "Azure Storage Accounts in Hot tier WITHOUT lifecycle management policy - CRITICAL ($82.80/TB/month potential savings - 46%)",
    },
    "storage_unnecessary_grs": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "confidence_high_days": 30,
        "description": "Azure Storage Accounts with GRS/RAGRS/GZRS in dev/test environments - LRS sufficient ($18/TB/month savings - 50%)",
    },
    "soft_deleted_blobs_accumulated": {
        "enabled": True,
        "max_retention_days": 30,  # Maximum recommended retention
        "min_deleted_size_gb": 10,  # Minimum size to flag
        "description": "Soft-deleted blobs with retention period >30 days - billed at same rate as active data ($13.77/account/month potential savings - 90%)",
    },
    "blobs_hot_tier_unused": {
        "enabled": True,
        "min_unused_days_cool": 30,  # Not accessed for 30+ days → Cool tier
        "min_unused_days_archive": 90,  # Not accessed for 90+ days → Archive tier
        "min_blob_size_gb": 0.1,  # Minimum blob size to consider
        "description": "Blobs in Hot tier not accessed for 30+ days - should be Cool/Archive ($84.96/TB/month savings - 94.5%)",
    },
    "storage_account_no_transactions": {
        "enabled": True,
        "min_no_transactions_days": 90,  # Zero transactions for 90 days
        "max_transactions_threshold": 100,  # Max transactions to consider "no activity"
        "confidence_critical_days": 90,
        "description": "Azure Storage Accounts with zero transactions over 90 days (Azure Monitor metrics) - consider archiving or deleting",
    },
    "blob_old_versions_accumulated": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging
        "max_versions_per_blob": 5,  # Maximum recommended versions to keep
        "min_blob_size_gb": 1,  # Minimum blob size to consider
        "description": "Blob versioning with excessive versions (>5 per blob) - each version costs full blob price ($186.48/account/month potential savings - 86%)",
    },
    # ===================================
    # AZURE FUNCTIONS (10 Scenarios - 100% Coverage)
    # ===================================
    "functions_never_invoked": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Azure Function App never invoked since creation (Premium: $388-1,553/month, Consumption: $0 idle)",
    },
    "functions_premium_plan_idle": {
        "enabled": True,
        "low_invocation_threshold": 100,  # <100 invocations/month
        "monitoring_period_days": 30,  # Monitor last 30 days
        "confidence_critical_days": 30,  # Critical if <50 invocations
        "confidence_high_days": 30,  # High if <100 invocations
        "confidence_medium_days": 30,  # Medium if <500 invocations
        "description": "Premium Function App with very low invocations (<100/month) - migrate to Consumption ($388/month P0 savings, 50% frequency)",
    },
    "functions_consumption_over_allocated_memory": {
        "enabled": False,  # Requires Application Insights memory metrics
        "memory_utilization_threshold": 50,  # <50% memory used
        "monitoring_period_days": 30,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Consumption Function with over-allocated memory (>50% unused) - reduce memory allocation ($2-20/month savings)",
    },
    "functions_always_on_consumption": {
        "enabled": True,
        "min_age_days": 7,  # Minimum age before flagging
        "description": "Always On configured on Consumption plan (invalid config - no cost impact but cleanup recommended)",
    },
    "functions_premium_plan_oversized": {
        "enabled": True,
        "cpu_threshold": 20,  # <20% CPU utilization
        "monitoring_period_days": 30,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Premium Function App oversized (EP2/EP3 with low CPU) - downgrade to EP1 ($388-1,165/month P0 savings, 20% frequency)",
    },
    "functions_dev_test_premium": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging
        "dev_test_tags": ["dev", "test", "development", "testing", "staging"],  # Environment tags
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Premium Function App in dev/test environment - migrate to Consumption ($388/month P0 savings, 25% frequency)",
    },
    "functions_multiple_plans_same_app": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging
        "max_plans_per_app": 1,  # Maximum recommended plans per application
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Multiple App Service Plans for same application - consolidate into single plan ($388-776/month P1 savings, 10% frequency)",
    },
    "functions_low_invocation_rate_premium": {
        "enabled": True,
        "low_invocation_threshold": 1000,  # <1000 invocations/month
        "monitoring_period_days": 30,
        "confidence_critical_days": 30,  # Critical if <500 invocations
        "confidence_high_days": 30,  # High if <1000 invocations
        "confidence_medium_days": 30,  # Medium if <5000 invocations
        "description": "Premium Function App with low invocation rate (<1000/month) via Application Insights ($388/month P0 savings, 40% frequency)",
    },
    "functions_high_error_rate": {
        "enabled": True,
        "high_error_rate_threshold": 50,  # >50% error rate
        "monitoring_period_days": 30,
        "confidence_critical_days": 30,  # Critical if >70% errors
        "confidence_high_days": 30,  # High if >50% errors
        "description": "Function App with high error rate (>50%) via Application Insights - fix errors to reduce waste ($0.26-233/month P2 savings)",
    },
    "functions_long_execution_time": {
        "enabled": True,
        "long_execution_threshold": 5,  # >5 minutes average execution
        "monitoring_period_days": 30,
        "confidence_critical_days": 30,  # Critical if >10 min
        "confidence_high_days": 30,  # High if >5 min
        "confidence_medium_days": 30,  # Medium if >3 min
        "description": "Function App with long execution time (>5 min avg) via Application Insights - optimize code ($72/month P1 savings, 15% frequency)",
    },
    # ===================================
    # AZURE COSMOS DB TABLE API (12 Scenarios - 100% Coverage)
    # ===================================
    # P0 Scenarios - Critical ROI ($31,177/year)
    "cosmosdb_table_api_low_traffic": {
        "enabled": True,
        "min_age_days": 30,  # Minimum age before flagging
        "max_requests_per_sec_threshold": 100,  # <100 req/sec = migrate to Azure Table Storage
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Cosmos DB Table API with low traffic (<100 req/sec) - migrate to Azure Table Storage ($291.60/account/month savings - 90%)",
    },
    "cosmosdb_table_over_provisioned_ru": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "over_provisioned_threshold": 30,  # <30% RU utilization = over-provisioned
        "recommended_buffer": 1.3,  # 30% buffer above peak usage
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Cosmos DB Table API with RU utilization <30% over 30 days - reduce RU/s ($227-682/month savings - 70%)",
    },
    "cosmosdb_table_high_storage_low_throughput": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "min_storage_gb_threshold": 500,  # >500 GB storage
        "max_ru_utilization_threshold": 20,  # <20% RU utilization
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API with high storage (>500GB) + low RU (<20%) - migrate to Azure Table Storage ($850/month savings)",
    },
    "cosmosdb_table_idle": {
        "enabled": True,
        "min_age_days": 30,  # Zero requests for > 30 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "max_requests_threshold": 100,  # <100 total requests = idle
        "confidence_critical_days": 90,  # CRITICAL - very expensive idle resource
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API idle (0 requests over 30 days) - CRITICAL waste ($324/month per account)",
    },
    "cosmosdb_table_autoscale_not_scaling_down": {
        "enabled": True,
        "min_age_days": 14,  # Stable for > 14 days
        "monitoring_days": 30,  # Azure Monitor lookback period
        "autoscale_stuck_threshold": 95,  # >95% time at max RU/s
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Cosmos DB Table API autoscale stuck at max (>95% time) - switch to manual provisioned ($129/month savings - 33%)",
    },
    # P1 Scenarios - High ROI ($15,912/year)
    "cosmosdb_table_unnecessary_multi_region": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "min_regions": 2,  # Flag if >= 2 regions
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API multi-region in dev/test - use single-region ($324/month per extra region - 50%)",
    },
    "cosmosdb_table_continuous_backup_unused": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "lookback_days": 90,  # Check restore history over 90 days
        "compliance_tags": ["compliance", "hipaa", "pci", "sox", "gdpr", "regulated"],
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API continuous backup without compliance tags - switch to periodic ($156/TB/month savings - 44%)",
    },
    "cosmosdb_table_empty_tables": {
        "enabled": True,
        "min_age_days": 30,  # Empty for > 30 days
        "min_provisioned_ru": 400,  # Minimum RU/s per table
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API with empty tables provisioned - delete empty tables ($25.92/table/month waste)",
    },
    "cosmosdb_table_throttled_need_autoscale": {
        "enabled": True,
        "min_age_days": 7,  # Stable for > 7 days
        "monitoring_days": 14,  # Azure Monitor lookback period
        "throttling_threshold": 5,  # >5% throttling rate
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Cosmos DB Table API manual provisioned with throttling (>5%) - enable autoscale to prevent errors",
    },
    # P2 Scenarios - Medium ROI ($3,448/year)
    "cosmosdb_table_never_used": {
        "enabled": True,
        "min_age_days": 30,  # Never used for > 30 days
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API never used (0 tables created) - cleanup recommended ($324/month waste)",
    },
    "cosmosdb_table_unnecessary_zone_redundancy": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API zone-redundant in dev/test - disable zone redundancy ($37/month savings - 15%)",
    },
    "cosmosdb_table_analytical_storage_never_used": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "lookback_days": 90,  # Check analytical query history over 90 days
        "confidence_high_days": 90,
        "confidence_medium_days": 30,
        "description": "Cosmos DB Table API analytical storage never used - disable analytical store ($30/TB/month savings)",
    },
    # ===================================
    # AZURE CONTAINER APPS (16 Scenarios - 100% Coverage)
    # ===================================
    # Phase 1 - Detection Simple (10 scenarios)
    "container_app_stopped": {
        "enabled": True,
        "min_stopped_days": 30,  # Stopped (min/max replicas = 0) for > 30 days
        "min_age_days": 7,  # Don't alert on newly created apps
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,  # High confidence after 60 days
        "confidence_medium_days": 30,  # Medium confidence after 30 days
        "description": "Container Apps stopped (minReplicas=0, maxReplicas=0) since >30 days - Dedicated plan pays full cost ($146/month D4)",
    },
    "container_app_zero_replicas": {
        "enabled": True,
        "min_zero_replica_days": 30,  # Zero replicas in production for > 30 days
        "exclude_dev_environments": True,  # dev/test scale-to-zero is legitimate
        "dev_environments": ["dev", "test", "development", "testing", "staging", "qa"],
        "confidence_high_days": 30,
        "description": "Container Apps with 0 replicas in production environment - Dedicated environment charged even with 0 replicas ($146/month D4)",
    },
    "container_app_unnecessary_premium_tier": {
        "enabled": True,
        "max_utilization_threshold": 50,  # <50% profile utilization = waste
        "min_observation_days": 30,  # Monitor utilization for 30 days
        "confidence_critical_days": 60,  # Critical if <25% utilization
        "confidence_high_days": 30,  # High if <50% utilization
        "description": "Dedicated Workload Profiles (D4/D8/D16/D32) with <50% utilization - migrate to Consumption plan ($67-1,089/month savings)",
    },
    "container_app_dev_zone_redundancy": {
        "enabled": True,
        "min_age_days": 30,  # Stable for > 30 days
        "dev_environments": ["dev", "test", "development", "testing", "staging", "qa", "nonprod"],
        "confidence_high_days": 30,
        "description": "Zone-redundant environments in dev/test - disable zone redundancy ($19.71/month savings - 25%)",
    },
    "container_app_no_ingress_configured": {
        "enabled": True,
        "min_age_days": 60,  # Allow time for configuration
        "allow_internal_only": False,  # Alert even on internal-only ingress
        "confidence_medium_days": 60,
        "description": "Container Apps without ingress configured - consider Azure Functions or Container Instances Jobs ($78.83/month savings)",
    },
    "container_app_empty_environment": {
        "enabled": True,
        "min_empty_days": 30,  # Environment empty for > 30 days
        "exclude_newly_created": True,  # Grace period for new environments
        "grace_period_days": 7,
        "confidence_critical_days": 60,  # Critical after 60 days
        "confidence_medium_days": 30,
        "description": "Managed Environments with 0 Container Apps - Dedicated profiles charged even when empty ($146/month D4)",
    },
    "container_app_unused_revision": {
        "enabled": True,
        "max_inactive_revisions": 5,  # Keep max 5 inactive revisions
        "min_revision_age_days": 90,  # Revisions older than 90 days
        "confidence_low_days": 90,
        "description": "Container Apps with >5 inactive revisions (>90 days old) - cleanup recommended for hygiene (minimal cost impact)",
    },
    "container_app_overprovisioned_cpu_memory": {
        "enabled": True,
        "min_overprovisioning_threshold": 3,  # Allocation 3x+ actual usage
        "min_observation_days": 30,  # Requires Azure Monitor metrics
        "confidence_high_days": 30,  # With metrics
        "confidence_medium_days": 30,  # Without metrics (heuristics)
        "description": "Container Apps with CPU/memory allocation 3x+ actual usage - rightsizing recommended ($118.24/month savings)",
    },
    "container_app_custom_domain_unused": {
        "enabled": True,
        "min_observation_days": 60,  # Monitor HTTP requests for 60 days
        "max_requests_threshold": 10,  # <10 total requests = unused
        "confidence_high_days": 60,
        "description": "Custom domains configured with 0 HTTP requests over 60 days - remove unused custom domain (cleanup + certificate costs)",
    },
    "container_app_secrets_unused": {
        "enabled": True,
        "min_age_days": 60,  # Secrets unreferenced for > 60 days
        "confidence_medium_days": 60,
        "description": "Secrets defined but not referenced by containers or Dapr - security hygiene (no direct cost)",
    },
    # Phase 2 - Azure Monitor Métriques (6 scenarios)
    "container_app_low_cpu_utilization": {
        "enabled": True,
        "max_cpu_utilization_percent": 15,  # CPU <15% = over-provisioned
        "min_observation_days": 30,  # Azure Monitor lookback period
        "recommended_buffer": 1.3,  # 30% buffer above peak usage
        "confidence_critical_days": 30,  # Critical if <10%
        "confidence_high_days": 30,  # High if <15%
        "confidence_medium_days": 30,  # Medium if <20%
        "description": "Container Apps with CPU utilization <15% over 30 days - downsize recommended ($94.60/month savings - 75%)",
    },
    "container_app_low_memory_utilization": {
        "enabled": True,
        "max_memory_utilization_percent": 20,  # Memory <20% = over-provisioned
        "min_observation_days": 30,  # Azure Monitor lookback period
        "confidence_critical_days": 30,  # Critical if <15%
        "confidence_high_days": 30,  # High if <20%
        "confidence_medium_days": 30,  # Medium if <30%
        "description": "Container Apps with memory utilization <20% over 30 days - downsize recommended ($23.64/month savings - 75%)",
    },
    "container_app_zero_http_requests": {
        "enabled": True,
        "min_observation_days": 60,  # Monitor HTTP requests for 60 days
        "max_requests_threshold": 100,  # <100 total requests = unused
        "confidence_critical_days": 90,  # Critical after 90 days
        "confidence_high_days": 60,
        "description": "Container Apps with 0 HTTP requests over 60 days - stop app or investigate backend usage ($78.83/month waste - 100%)",
    },
    "container_app_high_replica_low_traffic": {
        "enabled": True,
        "min_avg_replicas": 5,  # Alert if average replicas >= 5
        "max_requests_per_replica_per_sec": 10,  # <10 req/sec per replica = over-scaled
        "min_observation_days": 30,  # Azure Monitor lookback period
        "confidence_high_days": 30,  # High if <5 req/sec/replica
        "confidence_medium_days": 30,  # Medium if <10 req/sec/replica
        "description": "Container Apps with >5 replicas + <10 req/sec per replica - reduce maxReplicas ($276.32/month savings - 70%)",
    },
    "container_app_autoscaling_not_triggering": {
        "enabled": True,
        "min_observation_days": 30,  # Monitor replica variance for 30 days
        "min_scale_events": 5,  # Expected minimum scale events
        "max_stddev_threshold": 0.5,  # Low variance = autoscale not working
        "confidence_medium_days": 30,
        "description": "Autoscale configured but replicas never change (stddev <0.5) - fix autoscale rules or switch to manual (waste capacity or underprovisioned)",
    },
    "container_app_cold_start_issues": {
        "enabled": True,
        "max_avg_cold_start_ms": 10000,  # >10 seconds average cold start
        "min_cold_start_count": 50,  # At least 50 cold starts in period
        "min_observation_days": 30,  # Azure Monitor lookback period
        "confidence_high_days": 30,
        "description": "Container Apps with minReplicas=0 + cold starts >10 sec - set minReplicas=1 for better UX (trade-off: +$39.42/month vs cold start elimination)",
    },
    # ===== Azure Virtual Desktop (18 scenarios - 100% coverage) =====
    # Phase 1 - Detection Simple (12 scenarios)
    "avd_host_pool_empty": {
        "enabled": True,
        "min_empty_days": 30,
        "min_age_days": 7,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Host pools empty (0 session hosts) since >30 days - minimal infrastructure cost but wasteful ($0-146/month depending on environment)",
    },
    "avd_session_host_stopped": {
        "enabled": True,
        "min_stopped_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "Session hosts deallocated >30 days - still paying for disks ($32/month per host: $12.29 OS disk + FSLogix)",
    },
    "avd_session_host_never_used": {
        "enabled": True,
        "min_age_days": 30,
        "confidence_high_days": 30,
        "description": "Session hosts created >30 days ago but never had user sessions - 100% waste ($140-180/month per host)",
    },
    "avd_host_pool_no_autoscale": {
        "enabled": True,
        "min_hosts_for_autoscale": 5,
        "min_savings_threshold": 100,  # Only alert if potential savings ≥$100/month
        "exclude_environments": ["prod", "production"],
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Pooled host pools without autoscale (always-on) - waste 60-70% ($933/month for 10 hosts vs $308 with autoscale)",
    },
    "avd_host_pool_over_provisioned": {
        "enabled": True,
        "max_utilization_threshold": 30,  # <30% utilization = over-provisioned
        "recommended_buffer": 1.3,  # 30% headroom above average
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "Host pools with <30% capacity utilization - reduce session hosts ($840/month savings for 10→4 hosts)",
    },
    "avd_application_group_empty": {
        "enabled": True,
        "min_age_days": 30,
        "confidence_medium_days": 30,
        "description": "RemoteApp application groups with 0 applications configured - no direct cost but complexity waste",
    },
    "avd_workspace_empty": {
        "enabled": True,
        "min_age_days": 30,
        "confidence_high_days": 30,
        "description": "Workspaces with no application groups attached - hygiene issue",
    },
    "avd_premium_disk_in_dev": {
        "enabled": True,
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "min_age_days": 30,
        "confidence_high_days": 30,
        "description": "Session hosts with Premium SSD in dev/test environments - migrate to StandardSSD ($10.11/month savings per host)",
    },
    "avd_unnecessary_availability_zones": {
        "enabled": True,
        "dev_environments": ["dev", "test", "staging", "qa"],
        "min_age_days": 30,
        "confidence_high_days": 30,
        "description": "Session hosts deployed across multiple zones in dev/test - zone redundancy adds ~25% overhead ($350/month for 10 hosts)",
    },
    "avd_personal_desktop_never_used": {
        "enabled": True,
        "min_unused_days": 60,
        "confidence_high_days": 60,
        "description": "Personal desktops assigned but never/rarely used (60+ days) - 100% waste ($140-180/month per desktop)",
    },
    "avd_fslogix_oversized": {
        "enabled": True,
        "max_utilization_threshold": 50,
        "premium_min_iops": 3000,  # If avg IOPS <3000, Premium not needed
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Azure Files Premium for FSLogix with low utilization (<50%) or low IOPS - migrate to Standard ($143/month savings per 1TB)",
    },
    "avd_session_host_old_vm_generation": {
        "enabled": True,
        "max_generation_allowed": 3,  # Alert if VM generation ≤v3
        "min_age_days": 60,
        "confidence_medium_days": 60,
        "description": "Session hosts using old VM generations (v3 vs v5) - upgrade for 20% cost savings + 20% performance gain ($28/month per host)",
    },
    # Phase 2 - Azure Monitor Metrics (6 scenarios)
    "avd_low_cpu_utilization": {
        "enabled": True,
        "max_cpu_utilization_percent": 15,
        "min_observation_days": 30,
        "recommended_buffer": 1.3,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "Session hosts with <15% avg CPU utilization - downsize VM ($70/month savings: D4s_v4→D2s_v4)",
    },
    "avd_low_memory_utilization": {
        "enabled": True,
        "max_available_memory_threshold": 80,  # >80% available = <20% used
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "description": "Session hosts with low memory usage (<20%) - migrate E-series→D-series ($40/month savings: E4s_v4→D4s_v4)",
    },
    "avd_zero_user_sessions": {
        "enabled": True,
        "min_observation_days": 60,
        "max_sessions_threshold": 0,
        "confidence_critical_days": 60,
        "description": "Host pools with 0 user sessions for 60+ days - delete entire pool (100% waste: $700/month for 5 hosts)",
    },
    "avd_high_host_count_low_users": {
        "enabled": True,
        "min_avg_hosts": 5,
        "max_utilization_threshold": 20,  # Severe over-provisioning
        "recommended_buffer": 1.3,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "description": "Many session hosts but few concurrent users (<20% capacity) - reduce hosts ($1,960/month savings: 20→6 hosts)",
    },
    "avd_disconnected_sessions_waste": {
        "enabled": True,
        "min_disconnected_threshold": 5,  # Avg disconnected sessions
        "recommended_max_timeout": 14400,  # 4 hours in seconds
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "description": "High disconnected sessions without timeout config - configure timeout to reclaim capacity ($140-280/month potential savings)",
    },
    "avd_peak_hours_mismatch": {
        "enabled": True,
        "min_mismatch_hours": 2,  # Alert if ≥2h schedule mismatch
        "peak_threshold_percent": 70,  # % of max to consider as peak
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "description": "Autoscale peak hours don't match actual usage patterns - adjust schedule ($2,301/month waste: 4h/day mismatch × 10 hosts)",
    },
    # ===== Azure HDInsight Spark Cluster (18 scenarios - 100% coverage) =====
    # Phase 1 - Detection Simple (10 scenarios)
    "hdinsight_spark_cluster_stopped": {
        "enabled": True,
        "min_stopped_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "description": "Spark cluster stopped >7 days - still paying storage costs (~$840/month for small cluster)",
    },
    "hdinsight_spark_cluster_never_used": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_high_days": 14,
        "description": "Spark cluster never executed any jobs since creation (14+ days) - 100% waste ($8,400/month typical cluster)",
    },
    "hdinsight_spark_premium_storage_dev": {
        "enabled": True,
        "dev_environments": ["dev", "test", "staging", "qa", "development", "nonprod"],
        "min_age_days": 7,
        "confidence_high_days": 7,
        "description": "Premium storage in dev/test environments - migrate to Standard ($800/month savings per cluster)",
    },
    "hdinsight_spark_no_autoscale": {
        "enabled": True,
        "min_worker_nodes": 5,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "No autoscale configured with >= 5 worker nodes - waste 40-60% during low-load periods ($5,600/month for 24/7 cluster)",
    },
    "hdinsight_spark_outdated_version": {
        "enabled": True,
        "min_supported_versions": ["3.2", "3.3"],  # Spark versions
        "confidence_critical_days": 90,
        "description": "Outdated Spark version (security risk + no support) - upgrade to 3.3+ or migrate to Synapse/Databricks",
    },
    "hdinsight_spark_external_metastore_unused": {
        "enabled": True,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "description": "External metastore (SQL DB) configured but never accessed - $73/month wasted on S0 tier",
    },
    "hdinsight_spark_empty_cluster": {
        "enabled": True,
        "min_age_days": 14,
        "max_data_processed_gb": 1,
        "confidence_high_days": 14,
        "description": "Cluster processes <1GB data in 14+ days - delete or migrate to serverless ($8,400/month waste)",
    },
    "hdinsight_spark_oversized_head_nodes": {
        "enabled": True,
        "max_recommended_head_node_size": "Standard_D4_v2",
        "confidence_medium_days": 30,
        "description": "Head nodes oversized (>D4_v2) - downsize head nodes ($200/month savings per node)",
    },
    "hdinsight_spark_unnecessary_edge_node": {
        "enabled": True,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "description": "Edge node provisioned but never used - remove edge node ($490/month savings for D13_v2)",
    },
    "hdinsight_spark_undersized_disks": {
        "enabled": True,
        "min_disk_size_gb": 256,
        "confidence_medium_days": 30,
        "description": "Worker node disks <256GB causing spill-to-disk issues - increase disk size or optimize jobs (performance issue)",
    },
    # Phase 2 - Azure Monitor + Ambari API Metrics (8 scenarios)
    "hdinsight_spark_low_cpu_utilization": {
        "enabled": True,
        "max_cpu_utilization_percent": 20,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "Worker nodes with <20% avg CPU utilization - downsize worker nodes ($2,800/month savings: 10 workers → 6 workers)",
    },
    "hdinsight_spark_zero_jobs_metrics": {
        "enabled": True,
        "min_observation_days": 30,
        "confidence_critical_days": 30,
        "description": "0 Spark jobs submitted in 30+ days (Ambari metrics) - delete cluster ($8,400/month waste)",
    },
    "hdinsight_spark_idle_business_hours": {
        "enabled": True,
        "business_hours_start": 9,
        "business_hours_end": 17,
        "max_cpu_threshold_percent": 10,
        "min_observation_days": 14,
        "confidence_high_days": 14,
        "description": "Cluster idle (<10% CPU) during business hours (9-5) - investigate usage patterns or delete ($8,400/month waste)",
    },
    "hdinsight_spark_high_yarn_memory_waste": {
        "enabled": True,
        "max_memory_utilization_percent": 40,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "description": "YARN containers using <40% allocated memory - reduce executor memory config ($3,360/month savings: 10 workers → 6 workers)",
    },
    "hdinsight_spark_excessive_shuffle_data": {
        "enabled": True,
        "max_shuffle_data_ratio": 5.0,  # Shuffle data / Input data ratio
        "min_observation_days": 14,
        "confidence_medium_days": 14,
        "description": "Jobs with shuffle data >5x input data - optimize partition strategy (performance + cost issue)",
    },
    "hdinsight_spark_autoscale_not_working": {
        "enabled": True,
        "max_worker_node_variance": 1,  # Worker count stddev
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "description": "Autoscale configured but worker count never changes (variance <1) - fix autoscale rules or disable",
    },
    "hdinsight_spark_low_memory_utilization": {
        "enabled": True,
        "max_memory_utilization_percent": 25,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "description": "Worker nodes with <25% memory utilization - downsize to memory-optimized series ($1,200/month savings)",
    },
    "hdinsight_spark_high_job_failure_rate": {
        "enabled": True,
        "max_job_failure_rate_percent": 25,
        "min_jobs_count": 20,
        "min_observation_days": 14,
        "confidence_high_days": 14,
        "description": "Job failure rate >25% - investigate job errors or cluster misconfig (waste compute + developer time)",
    },
    # ===== Azure Machine Learning Compute Instance (18 scenarios - 100% coverage) =====
    # Phase 1 - Detection Simple (10 scenarios)
    "ml_compute_instance_no_auto_shutdown": {
        "enabled": True,
        "min_age_days": 7,
        "assumed_usage_hours_per_day": 8,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "description": "Compute instance running 24/7 without auto-shutdown or schedule - waste 67% if used 8h/day ($112/month for Standard_DS3_v2)",
    },
    "ml_compute_instance_gpu_for_cpu_workload": {
        "enabled": True,
        "min_age_days": 14,
        "max_gpu_utilization_percent": 5,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "GPU instance (NC/ND series) with 0% GPU usage - switch to CPU instance to save 60-80% ($514/month waste for NC6)",
    },
    "ml_compute_instance_stopped_30_days": {
        "enabled": True,
        "min_stopped_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 90,
        "confidence_critical_days": 180,
        "description": "Compute instance stopped >30 days - still paying storage costs ($22/month) - consider deletion",
    },
    "ml_compute_instance_over_provisioned": {
        "enabled": True,
        "min_age_days": 14,
        "max_cpu_utilization_percent": 30,
        "max_memory_utilization_percent": 40,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Over-provisioned instance (<30% CPU, <40% RAM) - downsize to save 40-60% ($75/month for DS12_v2 → DS3_v2)",
    },
    "ml_compute_instance_never_accessed": {
        "enabled": True,
        "min_age_days": 60,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "Compute instance created but never accessed (0 activity in 60+ days) - 100% waste ($143/month for DS3_v2)",
    },
    "ml_compute_instance_multiple_per_user": {
        "enabled": True,
        "min_instances_per_user": 2,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "User has multiple compute instances (duplication) - consolidate to 1 instance to save 50% ($286/month for 2× DS3_v2)",
    },
    "ml_compute_instance_premium_ssd_unnecessary": {
        "enabled": True,
        "min_age_days": 14,
        "max_disk_iops_utilization_percent": 30,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Premium SSD when Standard SSD sufficient (<30% IOPS usage) - save 60% on storage ($120/month for 1TB Premium)",
    },
    "ml_compute_instance_no_idle_shutdown": {
        "enabled": True,
        "min_age_days": 7,
        "has_schedule_shutdown": True,
        "confidence_medium_days": 7,
        "confidence_high_days": 21,
        "description": "Schedule shutdown configured but no idle shutdown - waste during work hours when inactive ($67/month for 4h/day idle)",
    },
    "ml_compute_instance_dev_high_performance_sku": {
        "enabled": True,
        "exclude_environments": ["prod", "production"],
        "min_vcpu_count": 16,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "description": "Dev/test environment using high-performance SKU (>=16 vCPU) - overkill for development ($500/month for E16s_v3)",
    },
    "ml_compute_instance_old_sdk_deprecated_image": {
        "enabled": True,
        "min_image_age_days": 365,
        "confidence_medium_days": 180,
        "confidence_high_days": 365,
        "description": "Compute instance using old SDK version or deprecated image (>1 year old) - security risk + missing features",
    },
    # Phase 2 - Detection avec métriques Azure Monitor + Azure ML API (8 scenarios)
    "ml_compute_instance_low_cpu_utilization": {
        "enabled": True,
        "max_avg_cpu_percent": 10,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "CPU utilization <10% avg over 30 days - instance oversized or underused ($107/month waste for 75% reduction)",
    },
    "ml_compute_instance_low_gpu_utilization": {
        "enabled": True,
        "max_avg_gpu_percent": 15,
        "min_observation_days": 14,
        "confidence_high_days": 14,
        "confidence_critical_days": 30,
        "description": "GPU utilization <15% for GPU instance - switch to CPU instance to save 60-80% ($500/month for NC6)",
    },
    "ml_compute_instance_idle_business_hours": {
        "enabled": True,
        "business_hours_start": 9,
        "business_hours_end": 17,
        "max_cpu_percent_business_hours": 5,
        "min_observation_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Instance idle during business hours (9 AM - 5 PM <5% CPU) - enable auto-shutdown to save 50% ($54/month)",
    },
    "ml_compute_instance_no_jupyter_activity": {
        "enabled": True,
        "min_days_no_notebook_activity": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "No Jupyter notebook activity (0 kernels, 0 notebook opens) for 30+ days - 100% waste ($143/month)",
    },
    "ml_compute_instance_no_training_jobs": {
        "enabled": True,
        "min_days_no_training_jobs": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "No training jobs submitted (via Azure ML SDK) for 30+ days - instance unused ($143/month waste)",
    },
    "ml_compute_instance_low_memory_utilization": {
        "enabled": True,
        "max_avg_memory_percent": 25,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Memory utilization <25% avg over 30 days - downsize to save 50% ($71/month for E8s_v3 → E4s_v3)",
    },
    "ml_compute_instance_network_idle": {
        "enabled": True,
        "max_network_bytes_per_day": 1048576,  # 1 MB/day
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "Network idle (< 1 MB/day in+out) for 30+ days - instance not doing anything ($143/month waste)",
    },
    "ml_compute_instance_disk_io_near_zero": {
        "enabled": True,
        "max_disk_iops_per_day": 100,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "Disk I/O near zero (<100 IOPS/day) for 30+ days - instance idle or not used ($143/month waste)",
    },
    # ===== Azure App Service (Web Apps) (18 scenarios - 100% coverage) =====
    # Phase 1 - Detection Simple (10 scenarios)
    "app_service_plan_empty": {
        "enabled": True,
        "min_empty_days": 7,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "App Service Plan with 0 apps deployed >7 days - 100% waste ($70-876/month depending on SKU)",
    },
    "app_service_premium_in_dev": {
        "enabled": True,
        "exclude_environments": ["prod", "production"],
        "premium_tiers": ["Premium", "PremiumV2", "PremiumV3", "Isolated"],
        "confidence_high_days": 7,
        "description": "Premium tier (P1v2+) in dev/test - downgrade to Basic/Standard to save 62% ($91/month P1v2→B2)",
    },
    "app_service_no_auto_scale": {
        "enabled": True,
        "min_instances_for_autoscale": 2,
        "min_age_days": 14,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "No auto-scale configured with fixed >=2 instances - waste 50% during low-load ($140/month for S2)",
    },
    "app_service_always_on_low_traffic": {
        "enabled": True,
        "max_requests_per_day": 100,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Always On enabled for low-traffic apps (<100 req/day) - 10-15% overhead waste ($7/month for S1)",
    },
    "app_service_unused_deployment_slots": {
        "enabled": True,
        "min_days_no_traffic": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Deployment slots with 0 traffic >30 days - each slot = additional instance cost ($146/month per P1v2 slot)",
    },
    "app_service_over_provisioned_plan": {
        "enabled": True,
        "max_cpu_utilization_percent": 30,
        "max_memory_utilization_percent": 40,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Over-provisioned plan (<30% CPU <40% RAM) - downsize to save 50% ($70/month S2→S1)",
    },
    "app_service_stopped_apps_paid_plan": {
        "enabled": True,
        "min_stopped_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "Stopped apps on paid plans >30 days - still paying plan cost ($70/month for S1)",
    },
    "app_service_multiple_plans_consolidation": {
        "enabled": True,
        "min_plans_for_consolidation": 2,
        "max_apps_per_plan_threshold": 5,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Multiple plans with <5 apps each - consolidate to save 33% ($70/month - 3× S1 → 1× S2)",
    },
    "app_service_vnet_integration_unused": {
        "enabled": True,
        "min_days_no_vnet_traffic": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "VNet integration configured but unused (0 traffic to VNet) - $0.15/GB wasted",
    },
    "app_service_old_runtime_version": {
        "enabled": True,
        "min_runtime_age_months": 12,
        "confidence_medium_days": 180,
        "confidence_high_days": 365,
        "description": "Old runtime version (>1 year old) - security risk + missing features (update to latest LTS)",
    },
    # Phase 2 - Detection avec métriques Azure Monitor (8 scenarios)
    "app_service_low_cpu_utilization": {
        "enabled": True,
        "max_avg_cpu_percent": 10,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "CPU utilization <10% avg over 30 days - downsize plan to save 50% ($52/month S2→S1)",
    },
    "app_service_low_memory_utilization": {
        "enabled": True,
        "max_avg_memory_percent": 30,
        "min_observation_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Memory utilization <30% avg over 30 days - downsize to save 40% ($42/month S2→B3)",
    },
    "app_service_low_request_count": {
        "enabled": True,
        "max_requests_per_day": 100,
        "min_observation_days": 30,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "Low request count (<100 req/day) for 30+ days - consider serverless ($70/month S1 waste)",
    },
    "app_service_no_traffic_business_hours": {
        "enabled": True,
        "business_hours_start": 9,
        "business_hours_end": 17,
        "max_requests_business_hours": 10,
        "min_observation_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "No traffic during business hours (9-5 PM <10 req) - enable auto-shutdown to save 40% ($28/month)",
    },
    "app_service_high_http_error_rate": {
        "enabled": True,
        "max_error_rate_percent": 50,
        "min_requests_count": 100,
        "min_observation_days": 7,
        "confidence_high_days": 7,
        "description": "HTTP error rate >50% - app misconfigured or broken (waste compute + investigate issues)",
    },
    "app_service_slow_response_time": {
        "enabled": True,
        "max_avg_response_time_seconds": 10,
        "min_observation_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 14,
        "description": "Slow response time (>10s avg) - performance issue or wrong SKU (investigate + optimize)",
    },
    "app_service_auto_scale_never_triggers": {
        "enabled": True,
        "min_days_with_autoscale": 30,
        "max_scale_events": 0,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "Auto-scale configured but never triggered (0 scale events) - fixed instances waste ($140/month for 2× S1)",
    },
    "app_service_cold_start_excessive": {
        "enabled": True,
        "max_cold_start_time_seconds": 30,
        "min_observation_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 14,
        "description": "Cold start time >30s - Always On disabled or wrong SKU (poor user experience + performance issue)",
    },
    # ===== Azure Networking (ExpressRoute, VPN, NICs) (8 scenarios - 100% coverage) =====
    # ExpressRoute Circuit (4 scenarios)
    "expressroute_circuit_not_provisioned": {
        "enabled": True,
        "min_not_provisioned_days": 30,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "ExpressRoute circuit Not Provisioned >30 days - paying $950-6,400/month for unusable circuit (100% waste)",
    },
    "expressroute_circuit_no_connection": {
        "enabled": True,
        "min_no_connection_days": 30,
        "min_age_days": 7,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "ExpressRoute circuit provisioned but no VNet Gateway connection >30 days - 100% waste ($950-6,400/month)",
    },
    "expressroute_gateway_orphaned": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "ExpressRoute Gateway with NO circuit attached - 100% waste ($139-1,367/month depending on SKU)",
    },
    "expressroute_circuit_underutilized": {
        "enabled": True,
        "max_utilization_threshold": 10.0,
        "min_underutilized_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "ExpressRoute circuit bandwidth <10% utilized - downgrade to save 80% ($760/month 1Gbps→200Mbps)",
    },
    # VPN Gateway (3 scenarios)
    "vpn_gateway_disconnected": {
        "enabled": True,
        "min_disconnected_days": 30,
        "min_age_days": 7,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "VPN Gateway disconnected (all connections down) >30 days - waste ($142-730/month depending on SKU)",
    },
    "vpn_gateway_basic_sku_deprecated": {
        "enabled": True,
        "min_age_days": 1,
        "confidence_high_days": 1,
        "confidence_critical_days": 7,
        "description": "VPN Gateway Basic SKU deprecated - security risk + support ending (upgrade to VpnGw1 required)",
    },
    "vpn_gateway_no_connections": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "confidence_critical_days": 60,
        "description": "VPN Gateway with 0 connections >14 days - 100% waste ($142-730/month depending on SKU)",
    },
    # Network Interfaces (1 scenario)
    "network_interface_orphaned": {
        "enabled": True,
        "min_age_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "Network Interface (NIC) not attached to VM >30 days - small waste but governance issue ($4.32/month per NIC)",
    },
    # ===================================
    # AZURE CACHE FOR REDIS - 16 NEW SCENARIOS
    # (redis_idle_cache and redis_over_sized_tier already exist above)
    # ===================================
    "redis_premium_in_dev": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis using Premium/Standard tier in dev/test environment - downgrade to Basic ($13-1,664/month savings)",
    },
    "redis_non_ssl_port_enabled": {
        "enabled": True,
        "min_age_days": 1,
        "confidence_high_days": 7,
        "confidence_medium_days": 1,
        "description": "Azure Cache for Redis with non-SSL port 6379 enabled - security risk and governance issue",
    },
    "redis_no_backup_configured": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis (Premium) without RDB/AOF persistence backup configured - data loss risk",
    },
    "redis_old_version": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis running deprecated version (<6) - security and performance risk",
    },
    "redis_no_firewall_rules": {
        "enabled": True,
        "min_age_days": 1,
        "confidence_high_days": 7,
        "confidence_medium_days": 1,
        "description": "Azure Cache for Redis with no firewall rules and public access enabled - security risk",
    },
    "redis_multiple_caches_same_rg": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Multiple Azure Cache for Redis instances in same resource group - consolidation opportunity ($104+/month savings)",
    },
    "redis_no_private_endpoint": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis (Premium) without private endpoint - security governance issue",
    },
    "redis_basic_tier_in_production": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis using Basic tier (no SLA) in production environment - reliability risk",
    },
    "redis_low_cpu_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "cpu_threshold_percent": 10.0,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cache for Redis with CPU <10% over 30 days - over-provisioned tier ($104-1,664/month savings)",
    },
    "redis_low_cache_hit_ratio": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "hit_ratio_threshold_percent": 50.0,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cache for Redis with cache hit ratio <50% - ineffective caching, review usage patterns",
    },
    "redis_low_operations_per_second": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "ops_threshold": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cache for Redis with <10 operations/sec - significantly under-utilized ($104-1,664/month waste)",
    },
    "redis_high_eviction_rate": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "eviction_threshold": 1000,
        "confidence_high_days": 7,
        "confidence_medium_days": 3,
        "description": "Azure Cache for Redis with >1000 evictions/day - cache too small or poor key management",
    },
    "redis_high_memory_fragmentation": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "fragmentation_ratio_threshold": 1.5,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure Cache for Redis with memory fragmentation ratio >1.5 - wasting allocated memory",
    },
    "redis_low_network_bandwidth": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "bandwidth_threshold_bytes": 1024,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cache for Redis with <1KB/sec network bandwidth - significantly under-utilized",
    },
    "redis_high_server_load": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "server_load_threshold_percent": 90.0,
        "confidence_high_days": 7,
        "confidence_medium_days": 3,
        "description": "Azure Cache for Redis with server load >90% - performance degradation, upgrade or optimize",
    },
    "redis_no_minimum_tls": {
        "enabled": True,
        "min_age_days": 1,
        "min_tls_version": "1.2",
        "confidence_high_days": 7,
        "confidence_medium_days": 1,
        "description": "Azure Cache for Redis without minimum TLS 1.2 enforced - security compliance risk",
    },
    # ===================================
    # AZURE EVENT HUBS (18 Scenarios)
    # ===================================
    "eventhub_namespace_idle": {
        "enabled": True,
        "min_age_days": 14,
        "idle_days": 30,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Event Hubs namespace with 0 incoming messages for 30+ days ($11-6,849/month waste)",
    },
    "eventhub_premium_in_dev": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs using Premium/Standard tier in dev/test environment ($22-1,094/month savings)",
    },
    "eventhub_no_consumer_groups": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs with only $Default consumer group - no active consumers processing events",
    },
    "eventhub_empty_namespace": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_critical_days": 60,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs namespace with 0 event hubs - paying base cost for empty namespace ($11-6,849/month)",
    },
    "eventhub_excessive_throughput_units": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "utilization_threshold_percent": 20.0,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with throughput unit utilization <20% - reduce TUs to save ($22/TU/month)",
    },
    "eventhub_auto_inflate_disabled": {
        "enabled": True,
        "min_age_days": 7,
        "min_throughput_units": 2,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs (Standard) with >=2 TUs without auto-inflate - risk of over-provisioning",
    },
    "eventhub_no_capture_configured": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs (Standard+) without Capture enabled - no event archival for replay/audit",
    },
    "eventhub_excessive_retention": {
        "enabled": True,
        "min_age_days": 7,
        "max_retention_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs with retention >7 days - additional storage costs for rarely-replayed events",
    },
    "eventhub_no_private_endpoint": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Event Hubs (Premium) without private endpoint - security governance issue",
    },
    "eventhub_multiple_namespaces_same_rg": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Multiple Azure Event Hubs namespaces in same resource group - consolidation opportunity",
    },
    "eventhub_low_incoming_messages": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "message_threshold_per_day": 100,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with <100 incoming messages/day - significantly under-utilized",
    },
    "eventhub_low_outgoing_messages": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "outgoing_ratio_threshold_percent": 10.0,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with outgoing/incoming ratio <10% - consumers not processing events",
    },
    "eventhub_low_throughput_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "utilization_threshold_percent": 10.0,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with TU utilization <10% - reduce throughput units ($22/TU/month savings)",
    },
    "eventhub_high_throttled_requests": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "throttle_threshold_per_day": 100,
        "confidence_high_days": 7,
        "confidence_medium_days": 3,
        "description": "Azure Event Hubs with >100 throttled requests/day - increase TUs or optimize producers",
    },
    "eventhub_zero_active_connections": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "confidence_critical_days": 60,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with 0 active AMQP/HTTP connections for 30+ days - no clients connected",
    },
    "eventhub_low_capture_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with Capture enabled but 0 messages captured - unnecessary Capture cost",
    },
    "eventhub_high_server_errors": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "error_rate_threshold_percent": 10.0,
        "confidence_high_days": 7,
        "confidence_medium_days": 3,
        "description": "Azure Event Hubs with server error rate >10% - misconfiguration or capacity issue",
    },
    "eventhub_low_incoming_bytes": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 30,
        "bytes_threshold_per_day": 1048576,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Event Hubs with <1 MB/day incoming data - significantly under-utilized namespace",
    },
    # ===================================
    # AZURE NETAPP FILES (18 Scenarios)
    # ===================================
    "netapp_volume_idle": {
        "enabled": True,
        "min_age_days": 14,
        "idle_days": 30,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure NetApp Files volume with no activity for 30+ days ($0.155-0.465/GiB/month waste)",
    },
    "netapp_premium_in_dev": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure NetApp Files using Premium/Ultra service level in dev/test - downgrade to Standard (50-67% savings)",
    },
    "netapp_volume_over_provisioned": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "usage_threshold_pct": 20,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume using <20% of provisioned quota - resize to reduce cost",
    },
    "netapp_no_snapshot_policy": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure NetApp Files volume without snapshot policy - no automated backup protection",
    },
    "netapp_orphan_snapshots": {
        "enabled": True,
        "min_age_days": 7,
        "max_snapshots": 50,
        "confidence_medium_days": 14,
        "confidence_high_days": 30,
        "description": "Azure NetApp Files volume with >50 snapshots consuming storage overhead",
    },
    "netapp_no_replication": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure NetApp Files production volume without cross-region replication - DR risk",
    },
    "netapp_old_snapshots": {
        "enabled": True,
        "min_age_days": 7,
        "max_snapshot_age_days": 90,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with snapshots older than 90 days - storage overhead",
    },
    "netapp_empty_capacity_pool": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_critical_days": 30,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure NetApp Files capacity pool with 0 volumes - full pool cost for nothing ($158-476/TiB/month)",
    },
    "netapp_pool_over_provisioned": {
        "enabled": True,
        "min_age_days": 14,
        "usage_threshold_pct": 30,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files pool with volume quotas using <30% of pool size - resize pool",
    },
    "netapp_multiple_pools_consolidation": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files account with multiple pools at same service level - consolidation opportunity",
    },
    "netapp_low_iops": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "iops_threshold": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with avg <10 IOPS - barely used, downgrade or delete",
    },
    "netapp_low_throughput": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "throughput_threshold_bytes_per_sec": 1048576,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with avg <1 MiB/s throughput - downgrade service level",
    },
    "netapp_low_read_ops": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "read_iops_threshold": 5,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with <5 read IOPS - write-only pattern, consider cheaper storage",
    },
    "netapp_low_write_ops": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "write_iops_threshold": 5,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with <5 write IOPS - read-only pattern, consider snapshot replica",
    },
    "netapp_high_latency": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "latency_threshold_ms": 10,
        "confidence_medium_days": 7,
        "description": "Azure NetApp Files Premium/Ultra volume with >10ms avg latency - not benefiting from premium tier",
    },
    "netapp_low_volume_allocated": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "allocation_threshold_pct": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with allocated size <10% of quota - resize volume to reduce cost",
    },
    "netapp_low_snapshot_usage": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files volume with snapshot policy but near-zero snapshot consumed size",
    },
    "netapp_pool_low_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "utilization_threshold_pct": 20,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure NetApp Files pool with <20% actual utilization via Azure Monitor - resize pool",
    },
    # ===================================
    # AZURE COGNITIVE SEARCH / AI SEARCH (18 Scenarios)
    # ===================================
    "search_service_idle": {
        "enabled": True,
        "min_age_days": 14,
        "idle_days": 30,
        "confidence_critical_days": 90,
        "confidence_high_days": 60,
        "confidence_medium_days": 30,
        "description": "Azure Cognitive Search with 0 queries for 30+ days ($75-6,061/month waste)",
    },
    "search_premium_in_dev": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 30,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search using S2+ tier in dev/test - downgrade to Basic ($75/month vs $1,010+/month)",
    },
    "search_no_indexes": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_critical_days": 30,
        "confidence_high_days": 14,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search with 0 documents/indexes - empty service ($75-6,061/month waste)",
    },
    "search_over_provisioned_replicas": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "min_replicas_threshold": 3,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with 3+ replicas but <10 QPS - reduce replicas ($252+/replica/month savings)",
    },
    "search_no_private_endpoint": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search (S2+) without private endpoint and public access enabled - security risk",
    },
    "search_old_api_version": {
        "enabled": True,
        "min_age_days": 7,
        "max_age_days": 730,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search service older than 2 years - missing vector search, semantic search features",
    },
    "search_multiple_services_same_rg": {
        "enabled": True,
        "min_age_days": 14,
        "confidence_medium_days": 14,
        "description": "Multiple Azure Cognitive Search services in same resource group - index consolidation opportunity",
    },
    "search_excessive_partitions": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "min_partitions_threshold": 2,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with multiple partitions but <50% storage usage - reduce partitions ($252+/partition/month)",
    },
    "search_no_diagnostic_logs": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search without diagnostic settings - cannot monitor performance or optimize",
    },
    "search_free_tier_in_production": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_high_days": 7,
        "description": "Azure Cognitive Search Free tier in production - 50MB storage, 3 indexes, no SLA",
    },
    "search_low_query_volume": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "query_threshold_per_day": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with <10 queries/day on paid tier - downsize SKU ($75-6,061/month)",
    },
    "search_low_document_count": {
        "enabled": True,
        "min_age_days": 14,
        "document_threshold": 1000,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search (S2+) with <1000 documents - downgrade to Basic tier ($934+/month savings)",
    },
    "search_high_query_latency": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "latency_threshold_ms": 500,
        "confidence_medium_days": 7,
        "description": "Azure Cognitive Search with >500ms avg query latency - investigate index design",
    },
    "search_high_throttled_queries": {
        "enabled": True,
        "min_age_days": 7,
        "monitoring_days": 7,
        "throttle_threshold_pct": 5,
        "confidence_high_days": 7,
        "confidence_medium_days": 3,
        "description": "Azure Cognitive Search with >5% throttled queries - add replicas or optimize queries",
    },
    "search_low_cpu_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "cpu_threshold_pct": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with estimated CPU <10% - downsize SKU or reduce replicas",
    },
    "search_low_storage_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "storage_threshold_pct": 10,
        "confidence_high_days": 30,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with <10% storage utilization - downsize tier or reduce partitions",
    },
    "search_low_skillset_executions": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "min_executions_per_day": 10,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search with AI enrichment but <10 skillset executions/day - remove unused pipelines",
    },
    "search_low_indexer_utilization": {
        "enabled": True,
        "min_age_days": 14,
        "monitoring_days": 7,
        "indexed_docs_threshold_per_day": 10,
        "confidence_medium_days": 14,
        "description": "Azure Cognitive Search indexer processing <10 docs/day - stale or misconfigured data pipeline",
    },
    # === GCP COMPUTE ENGINE INSTANCES (10 SCENARIOS) ===
    # Phase 1 - Simple Detection (7 scenarios)
    "compute_instance_stopped": {
        "enabled": True,
        "min_age_days": 30,  # Instance stopped for 30+ days
        "exclude_labels": {},  # Labels to exclude (e.g., {"environment": "backup"})
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "GCP Compute Engine instances stopped >30 days - paying for attached disks ($0.04-0.17/GB/month)",
    },
    "compute_instance_idle": {
        "enabled": True,
        "cpu_threshold": 5.0,  # CPU % max for idle detection
        "lookback_days": 14,  # Analysis period
        "min_datapoints": 50,  # Minimum Cloud Monitoring data points
        "exclude_labels": {},
        "confidence_high_days": 14,
        "description": "GCP Compute Engine instances with CPU <5% for 14+ days - 95%+ waste",
    },
    "compute_instance_overprovisioned": {
        "enabled": True,
        "cpu_min_threshold": 5.0,  # Minimum CPU to avoid overlap with idle
        "cpu_max_threshold": 30.0,  # Maximum CPU for over-provisioning
        "lookback_days": 14,
        "downgrade_ratio": 0.5,  # Recommend 50% vCPU reduction
        "confidence_medium_days": 14,
        "description": "GCP Compute Engine instances with CPU 5-30% - downgrade opportunities",
    },
    "compute_instance_old_generation": {
        "enabled": True,
        "old_generations": ["n1"],  # Machine generations considered old
        "preferred_generation": "n2d",  # Recommended modern generation
        "min_savings_threshold": 10.0,  # Minimum savings in $/month
        "confidence_medium_days": 7,
        "description": "GCP Compute Engine n1 instances - migrate to n2/n2d for 20-30% better cost/performance",
    },
    "compute_instance_no_spot": {
        "enabled": True,
        "spot_eligible_labels": ["batch", "dev", "test", "staging"],  # Workloads eligible for Spot
        "min_savings_threshold": 20.0,  # Minimum savings in $/month
        "exclude_production": True,  # Exclude instances with env=production label
        "confidence_high_days": 7,
        "description": "GCP Compute Engine instances eligible for Spot VMs - 60-91% savings potential",
    },
    "compute_instance_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],  # Required labels
        "governance_waste_pct": 0.05,  # 5% governance waste estimate
        "enforce_values": {},  # Optional: enforce label values (e.g., {"environment": ["dev", "staging", "prod"]})
        "confidence_medium_days": 7,
        "description": "GCP Compute Engine instances missing required labels - governance and visibility issues",
    },
    "compute_instance_devtest_247": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],  # Dev/test environment labels
        "min_uptime_days": 7,  # Minimum continuous uptime for detection
        "business_hours_per_day": 12,  # Optimal hours per day (8am-8pm)
        "business_days_per_week": 5,  # Optimal days per week (Mon-Fri)
        "confidence_high_days": 7,
        "description": "GCP Compute Engine dev/test instances running 24/7 - 64% savings with scheduled start/stop",
    },
    # Phase 2 - Advanced Detection with Cloud Monitoring (3 scenarios)
    "compute_instance_memory_waste": {
        "enabled": True,
        "memory_threshold": 40.0,  # Memory % max for over-provisioning
        "lookback_days": 14,
        "min_datapoints": 50,
        "require_monitoring_agent": True,  # Requires Cloud Monitoring Agent
        "confidence_high_days": 14,
        "description": "GCP Compute Engine instances with memory <40% - downgrade to highcpu variant",
    },
    "compute_instance_rightsizing": {
        "enabled": True,
        "min_savings_pct": 10.0,  # Minimum savings % for recommendation
        "safety_margin_cpu": 1.5,  # CPU safety margin multiplier
        "safety_margin_ram": 1.3,  # RAM safety margin multiplier
        "lookback_days": 14,
        "confidence_high_days": 14,
        "description": "GCP Compute Engine instances with rightsizing opportunities - holistic CPU+RAM analysis",
    },
    "compute_instance_burstable_waste": {
        "enabled": True,
        "max_burst_pct": 5.0,  # % time above baseline for burst detection
        "lookback_days": 14,
        "e2_baseline_cpu": {"e2-micro": 12.5, "e2-small": 25.0, "e2-medium": 50.0},
        "confidence_high_days": 14,
        "description": "GCP Compute Engine e2 instances not using burst capability - downgrade to f1/g1",
    },
    # === GCP PERSISTENT DISKS (10 SCENARIOS) ===
    # Phase 1 - Simple Detection (7 scenarios)
    "persistent_disk_unattached": {
        "enabled": True,
        "min_age_days": 7,  # Disk unattached for 7+ days
        "exclude_labels": {},  # Labels to exclude (e.g., {"backup": "true"})
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "GCP Persistent Disks unattached >7 days - 100% waste ($0.04-0.17/GB/month depending on type) 💰💰 P0",
    },
    "persistent_disk_attached_stopped": {
        "enabled": True,
        "min_age_days": 30,  # Instance stopped for 30+ days
        "exclude_boot_disks": False,  # Whether to exclude boot disks
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "GCP Persistent Disks attached to stopped instances >30 days - 100% waste 💰💰 P0",
    },
    "persistent_disk_never_used": {
        "enabled": True,
        "min_age_days": 7,  # Disk age before detection
        "zero_io_threshold": 0,  # Max I/O operations (0 = none)
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "description": "GCP Persistent Disks with zero I/O since creation >7 days - never used 💰💰 P1",
    },
    "persistent_disk_orphan_snapshots": {
        "enabled": True,
        "min_age_days": 30,  # Snapshot age before detection
        "exclude_labels": {},  # Labels to exclude (e.g., {"backup": "long-term"})
        "confidence_medium_days": 30,
        "description": "GCP Disk Snapshots whose source disk no longer exists >30 days - orphaned ($0.026/GB/month) 💰 P2",
    },
    "persistent_disk_old_type": {
        "enabled": True,
        "min_io_threshold": 100,  # Minimum IOPS/day to consider active
        "lookback_days": 7,  # Period for I/O analysis
        "performance_waste_factor": 0.6,  # % of upgrade cost as waste (60%)
        "confidence_medium_days": 7,
        "description": "GCP pd-standard disks with active workloads - performance waste, recommend pd-balanced 💰 P2",
    },
    "persistent_disk_overprovisioned_type": {
        "enabled": True,
        "iops_utilization_threshold": 0.5,  # 50% of pd-balanced capacity
        "lookback_days": 14,  # Analysis period
        "min_savings_threshold": 10.0,  # Minimum $/month savings
        "confidence_high_days": 14,
        "description": "GCP pd-ssd disks using <50% of pd-balanced capacity - downgrade to save 41% 💰💰 P1",
    },
    "persistent_disk_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],  # Required labels
        "governance_waste_pct": 0.05,  # 5% of disk cost as governance waste
        "confidence_medium_days": 0,
        "description": "GCP Persistent Disks missing required labels - governance waste (5% disk cost) 💰 P2",
    },
    # Phase 2 - Advanced Detection (3 scenarios)
    "persistent_disk_underutilized": {
        "enabled": True,
        "utilization_threshold": 10.0,  # % max throughput utilization
        "lookback_days": 14,  # Analysis period
        "min_datapoints": 50,  # Minimum Cloud Monitoring data points
        "confidence_high_days": 14,
        "description": "GCP Persistent Disks with <10% throughput utilization - downgrade type 💰💰 P1",
    },
    "persistent_disk_oversized": {
        "enabled": True,
        "free_space_threshold": 80.0,  # % minimum free space for detection
        "safety_buffer": 1.30,  # Size safety margin (1.30 = +30%)
        "min_savings_threshold": 5.0,  # Minimum $/month savings
        "lookback_days": 14,  # Analysis period
        "confidence_high_days": 14,
        "description": "GCP Persistent Disks with >80% free space - resize to save costs (requires agent) 💰💰 P1",
    },
    "persistent_disk_readonly": {
        "enabled": True,
        "max_write_ops_threshold": 10,  # Max write operations over period
        "lookback_days": 30,  # Analysis period
        "min_savings_threshold": 5.0,  # Minimum $/month savings
        "confidence_high_days": 30,
        "description": "GCP Persistent Disks with zero writes for 30 days - convert to snapshot to save 35-85% 💰💰 P1",
    },
    # === GCP DISK SNAPSHOTS (10 SCENARIOS) ===
    "gcp_disk_snapshot_orphaned": {
        "enabled": True,
        "min_age_days": 30,
        "min_size_gb": 1.0,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "GCP Disk Snapshots orphaned (source disk deleted >30 days) - 100% waste ($0.026-0.032/GB/month) 💰💰💰💰 P0",
    },
    "gcp_disk_snapshot_redundant": {
        "enabled": True,
        "max_snapshots_per_disk": 5,
        "recommended_snapshots_count": 3,
        "min_excess_storage_gb": 10.0,
        "confidence_medium_days": 7,
        "confidence_high_days": 10,
        "description": "GCP Disk Snapshots redundant (>5 snapshots per disk) - excess storage waste 💰💰💰 P0",
    },
    "gcp_disk_snapshot_old_unused": {
        "enabled": True,
        "old_snapshot_threshold_days": 365,
        "min_size_gb": 10.0,
        "confidence_medium_days": 365,
        "confidence_high_days": 540,
        "confidence_critical_days": 730,
        "description": "GCP Disk Snapshots old unused (>365 days, never restored) - retention excessive 💰💰💰 P1",
    },
    "gcp_disk_snapshot_no_retention_policy": {
        "enabled": True,
        "manual_snapshot_threshold_days": 90,
        "governance_waste_pct": 0.05,
        "check_retention_labels": True,
        "confidence_medium_days": 90,
        "confidence_high_days": 180,
        "description": "GCP Disk Snapshots without retention policy (manual, no governance) - accumulation risk 💰💰 P2",
    },
    "gcp_disk_snapshot_deleted_vm": {
        "enabled": True,
        "deleted_vm_threshold_days": 30,
        "check_vm_labels": True,
        "parse_description": True,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "description": "GCP Disk Snapshots of deleted VMs (instance deleted, purpose unclear) - 100% waste 💰💰💰💰 P0",
    },
    "gcp_disk_snapshot_failed": {
        "enabled": True,
        "failed_snapshot_threshold_days": 7,
        "min_size_gb": 1.0,
        "description": "GCP Disk Snapshots failed (status FAILED, unusable) - 100% waste 💰💰💰💰 P0",
    },
    "gcp_disk_snapshot_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "purpose"],
        "min_age_days": 7,
        "governance_waste_pct": 0.05,
        "description": "GCP Disk Snapshots untagged (missing labels) - governance waste 💰 P3",
    },
    "gcp_disk_snapshot_excessive_retention_nonprod": {
        "enabled": True,
        "nonprod_labels": ["dev", "test", "staging", "development"],
        "nonprod_retention_days": 90,
        "nonprod_max_snapshots": 10,
        "confidence_medium_days": 90,
        "confidence_high_days": 180,
        "description": "GCP Disk Snapshots excessive retention non-prod (dev/test >90 days) - retention excessive 💰💰💰 P1",
    },
    "gcp_disk_snapshot_duplicate": {
        "enabled": True,
        "duplicate_time_window_hours": 1.0,
        "size_tolerance_gb": 1.0,
        "min_size_gb": 10.0,
        "description": "GCP Disk Snapshots duplicate (created <1h apart, same content) - redundant 💰💰💰 P0",
    },
    "gcp_disk_snapshot_never_restored": {
        "enabled": True,
        "never_restored_threshold_days": 180,
        "check_restore_logs": True,
        "min_size_gb": 10.0,
        "confidence_medium_days": 180,
        "confidence_high_days": 365,
        "description": "GCP Disk Snapshots never restored (>180 days, never used) - unclear purpose 💰💰💰 P1",
    },
    # =================================================================
    # GCP STATIC EXTERNAL IPS DETECTION RULES (10 scenarios - Networking)
    # =================================================================
    "gcp_static_ip_unattached": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "GCP Static External IP reserved but unattached - 100% waste $2.88/month per IP 💰💰💰💰 P0",
    },
    "gcp_static_ip_stopped_vm": {
        "enabled": True,
        "min_stopped_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "GCP Static External IP attached to stopped VM - 100% waste $2.88/month per IP 💰💰💰💰 P0",
    },
    "gcp_static_ip_idle_resource": {
        "enabled": True,
        "cpu_threshold": 0.05,
        "lookback_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 14,
        "description": "GCP Static External IP attached to idle resource (CPU <5%) - potential waste 💰💰 P1",
    },
    "gcp_static_ip_premium_nonprod": {
        "enabled": True,
        "nonprod_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Static External IP premium tier on non-prod - network tier waste ($0.12/GB vs $0.085/GB egress) 💰💰 P2",
    },
    "gcp_static_ip_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "team"],
        "min_age_days": 7,
        "governance_waste_pct": 0.05,
        "description": "GCP Static External IP untagged (missing labels) - governance waste 💰 P3",
    },
    "gcp_static_ip_old_never_used": {
        "enabled": True,
        "min_age_days": 90,
        "confidence_medium_days": 90,
        "confidence_high_days": 180,
        "confidence_critical_days": 365,
        "description": "GCP Static External IP old never used (90+ days unattached) - 100% waste $2.88/month per IP 💰💰💰💰 P0",
    },
    "gcp_static_ip_wrong_type": {
        "enabled": True,
        "description": "GCP Static External IP wrong type (Global IP on VM instance) - architecture waste 💰💰 P3",
    },
    "gcp_static_ip_multiple_per_resource": {
        "enabled": True,
        "max_ips_per_resource": 1,
        "description": "GCP Static External IP multiple per resource - potential over-provisioning 💰💰 P1",
    },
    "gcp_static_ip_devtest_not_released": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "max_age_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "GCP Static External IP dev/test not released (>30 days) - 100% waste $2.88/month per IP 💰💰💰💰 P0",
    },
    "gcp_static_ip_orphaned": {
        "enabled": True,
        "description": "GCP Static External IP orphaned (resource deleted) - 100% waste $2.88/month per IP 💰💰💰💰 P0",
    },
    # =================================================================
    # GCP CLOUD LOAD BALANCERS DETECTION RULES (10 scenarios - Networking)
    # =================================================================
    # Impact: $5,000-$25,000/year per organization
    # Pricing: Forwarding rules ($0.025/hour first 5, $0.010/hour additional)
    # Phase 1: Simple detection (7 scenarios) - 90% of waste
    # Phase 2: Advanced analysis (3 scenarios) - 10% of waste
    # =================================================================
    "gcp_lb_zero_backends": {
        "enabled": True,
        "min_age_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "GCP Load Balancer with zero backends (empty backend service) - 100% waste $18-54/month 💰💰💰💰 P0",
    },
    "gcp_lb_all_backends_unhealthy": {
        "enabled": True,
        "min_unhealthy_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 30,
        "confidence_critical_days": 90,
        "description": "GCP Load Balancer all backends UNHEALTHY (7+ days) - 100% waste $18-54/month 💰💰💰💰 P0",
    },
    "gcp_lb_orphaned_forwarding_rules": {
        "enabled": True,
        "description": "GCP Load Balancer orphaned forwarding rules (target deleted) - 100% waste $7-18/month per rule 💰💰💰💰 P0",
    },
    "gcp_lb_zero_traffic": {
        "enabled": True,
        "idle_days": 30,
        "description": "GCP Load Balancer zero traffic (30+ days idle) - 100% waste $18-25/month 💰💰💰 P1",
    },
    "gcp_lb_devtest_unused": {
        "enabled": True,
        "idle_days": 14,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Load Balancer dev/test unused (14+ days idle) - 100% waste $18-25/month 💰💰 P2",
    },
    "gcp_lb_untagged": {
        "enabled": True,
        "required_labels": ["environment", "team", "application"],
        "governance_waste_pct": 0.05,
        "description": "GCP Load Balancer untagged (missing labels) - governance waste 💰 P2",
    },
    "gcp_lb_wrong_type": {
        "enabled": True,
        "single_region_threshold_pct": 0.95,
        "lookback_days": 30,
        "description": "GCP Load Balancer wrong type (Global LB for single-region traffic) - over-engineering waste 💰💰 P2",
    },
    "gcp_lb_multiple_single_backend": {
        "enabled": True,
        "description": "GCP Load Balancer multiple for single backend (consolidation opportunity) - savings $18+/month 💰💰 P1",
    },
    "gcp_lb_overprovisioned_backends": {
        "enabled": True,
        "cpu_threshold": 0.20,
        "lookback_days": 7,
        "description": "GCP Load Balancer over-provisioned backends (CPU <20%) - potential savings $50+/month per excess backend 💰💰 P1",
    },
    "gcp_lb_premium_tier_nonprod": {
        "enabled": True,
        "nonprod_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Load Balancer Premium tier on non-prod (use Standard tier) - 29% egress savings 💰💰 P2",
    },
    # =================================================================
    # GCP CLOUD NAT DETECTION RULES (10 scenarios)
    # =================================================================
    "gcp_nat_gateway_idle": {
        "enabled": True,
        "min_idle_days": 7,
        "confidence_medium_days": 7,
        "confidence_high_days": 14,
        "confidence_critical_days": 30,
        "description": "GCP Cloud NAT Gateway Idle (0 traffic) - $32.40/month minimum gateway cost 💰💰💰💰 P0",
    },
    "gcp_nat_over_allocated_ips": {
        "enabled": True,
        "vms_per_ip_threshold": 64,
        "description": "GCP Cloud NAT Over-Allocated IPs - $2.88/month per unused IP 💰💰💰 P0",
    },
    "gcp_nat_vms_with_external_ips": {
        "enabled": True,
        "description": "GCP VMs with External IPs using Cloud NAT - Double cost, NAT not needed 💰💰💰💰 P0",
    },
    "gcp_nat_large_deployments": {
        "enabled": True,
        "min_vm_count": 5,
        "description": "GCP Cloud NAT for Large Deployments - Self-managed NAT 3x cheaper for >5 VMs 💰💰 P1",
    },
    "gcp_nat_devtest_unused": {
        "enabled": True,
        "min_idle_days": 14,
        "devtest_labels": ["dev", "test", "staging", "development", "nonprod", "qa"],
        "description": "GCP Dev/Test Cloud NAT Unused - Idle 14+ days, delete to save $32.40/month 💰💰 P2",
    },
    "gcp_nat_duplicate_gateways": {
        "enabled": True,
        "description": "GCP Duplicate NAT Gateways for Same Subnet - $32.40/month per duplicate 💰💰 P2",
    },
    "gcp_nat_broken_router": {
        "enabled": True,
        "description": "GCP Cloud NAT with Missing/Broken Router - $32.40/month wasted, router not attached 💰💰 P2",
    },
    "gcp_nat_high_data_processing": {
        "enabled": True,
        "min_bytes_per_month": 1_000_000_000_000,  # 1TB
        "description": "GCP Cloud NAT High Data Processing (>1TB/month) - $45+/month data processing, migrate to External IPs 💰💰💰💰 P0",
    },
    "gcp_nat_regional_waste": {
        "enabled": True,
        "description": "GCP Cloud NAT in Unused Region (0 VMs) - $32.40/month wasted 💰💰💰 P1",
    },
    "gcp_nat_manual_vs_auto_allocate": {
        "enabled": True,
        "description": "GCP Cloud NAT Manual IP Allocation - Switch to AUTO_ALLOCATE for better cost efficiency 💰 P2",
    },
    # =================================================================
    # GCP GKE CLUSTERS DETECTION RULES (10 scenarios)
    # =================================================================
    "gke_cluster_empty": {
        "enabled": True,
        "min_age_days": 7,
        "description": "GCP GKE Cluster empty (no nodes) - management fee waste $73/month 💰💰💰💰 P0",
    },
    "gke_cluster_nodes_inactive": {
        "enabled": True,
        "min_inactive_days": 7,
        "ready_threshold": 0.0,
        "description": "GCP GKE Cluster all nodes inactive (not-ready) - 100% waste 💰💰💰💰 P0",
    },
    "gke_cluster_nodepool_overprovisioned": {
        "enabled": True,
        "min_pods_per_node_threshold": 2.0,
        "optimal_pods_per_node": 10,
        "exclude_autoscaling_enabled": True,
        "description": "GCP GKE Cluster over-provisioned (too many nodes for workload) 💰💰💰💰 P0",
    },
    "gke_cluster_old_machine_type": {
        "enabled": True,
        "old_generations": ["n1"],
        "preferred_generation": "n2",
        "min_savings_threshold": 20.0,
        "description": "GCP GKE Cluster old machine type (n1 → n2 migration saves -20-30%) 💰💰💰 P1",
    },
    "gke_cluster_devtest_247": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "min_uptime_days": 7,
        "business_hours_per_week": 60,
        "description": "GCP GKE Cluster dev/test 24/7 (should run business hours only) 💰💰💰 P1",
    },
    "gke_cluster_no_autoscaling": {
        "enabled": True,
        "min_variability_threshold": 30.0,
        "lookback_days": 14,
        "waste_factor": 0.5,
        "description": "GCP GKE Cluster no autoscaling (variable workload needs autoscaling) 💰💰💰 P1",
    },
    "gke_cluster_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "GCP GKE Cluster untagged (missing labels) - governance waste 5% 💰 P2",
    },
    "gke_cluster_nodes_underutilized": {
        "enabled": True,
        "cpu_threshold": 30.0,
        "memory_threshold": 40.0,
        "lookback_days": 14,
        "min_underutilized_percent": 0.5,
        "description": "GCP GKE Cluster nodes underutilized (CPU <30%, Memory <40%) - downgrade opportunity 💰💰💰 P1",
    },
    "gke_cluster_pods_overrequested": {
        "enabled": True,
        "usage_request_ratio_threshold": 0.5,
        "lookback_days": 14,
        "min_overrequested_percent": 0.3,
        "description": "GCP GKE Cluster pods over-requested (usage <50% requests) - right-size needed 💰💰 P2",
    },
    "gke_cluster_no_workloads": {
        "enabled": True,
        "min_no_workload_days": 7,
        "exclude_namespaces": ["kube-system", "kube-public", "kube-node-lease", "gke-managed-system"],
        "description": "GCP GKE Cluster no workloads (zero user pods >7 days) - 100% waste 💰💰💰💰 P0",
    },
    # =================================================================
    # GCP CLOUD RUN SERVICES DETECTION RULES (10 scenarios - 100% coverage)
    # =================================================================
    "gcp_cloud_run_never_used": {
        "enabled": True,
        "min_age_days": 30,
        "lookback_days": 30,
        "description": "GCP Cloud Run service never used (0 requests for 30+ days) - delete service 💰💰💰💰 P0",
    },
    "gcp_cloud_run_idle_min_instances": {
        "enabled": True,
        "traffic_threshold_rpm": 10,
        "lookback_days": 14,
        "description": "GCP Cloud Run service idle with min_instances > 0 (low traffic) - set min_instances = 0 💰💰💰💰 P0",
    },
    "gcp_cloud_run_overprovisioned": {
        "enabled": True,
        "cpu_threshold": 20,
        "memory_threshold": 20,
        "lookback_days": 14,
        "description": "GCP Cloud Run service overprovisioned (CPU/Memory < 20%) - right-size resources 💰💰💰 P1",
    },
    "gcp_cloud_run_nonprod_min_instances": {
        "enabled": True,
        "devtest_environments": ["dev", "test", "staging"],
        "description": "GCP Cloud Run dev/test service with min_instances > 0 - set min_instances = 0 💰💰💰💰 P0",
    },
    "gcp_cloud_run_cpu_always_allocated": {
        "enabled": True,
        "traffic_threshold_rpm": 100,
        "lookback_days": 14,
        "description": "GCP Cloud Run service with 'CPU always allocated' mode + sporadic traffic - switch to 'CPU during requests only' 💰💰💰 P1",
    },
    "gcp_cloud_run_untagged": {
        "enabled": True,
        "required_labels": ["environment"],
        "description": "GCP Cloud Run service untagged (missing labels) - governance waste 5% 💰 P2",
    },
    "gcp_cloud_run_excessive_max_instances": {
        "enabled": True,
        "max_instances_threshold": 100,
        "description": "GCP Cloud Run service excessive max_instances (> 100) - runaway cost risk 💰💰💰💰 P0",
    },
    "gcp_cloud_run_low_concurrency": {
        "enabled": True,
        "concurrency_threshold": 10,
        "description": "GCP Cloud Run service low concurrency (<= 10) - inefficient, 5-10x more instances needed 💰💰💰 P1",
    },
    "gcp_cloud_run_excessive_min_instances": {
        "enabled": True,
        "min_instances_threshold": 5,
        "cold_start_threshold_seconds": 2.0,
        "traffic_threshold_rpm": 100,
        "lookback_days": 14,
        "description": "GCP Cloud Run service excessive min_instances (>= 5) for fast cold start + low traffic - over-optimization waste 💰💰💰 P1",
    },
    "gcp_cloud_run_multi_region_redundant": {
        "enabled": True,
        "traffic_concentration_threshold": 80.0,
        "region_count_threshold": 3,
        "lookback_days": 14,
        "description": "GCP Cloud Run service deployed in 3+ regions but 80%+ traffic in 1 region - remove redundant regions 💰💰💰 P1",
    },
    # GCP Cloud Functions Detection Rules
    "gcp_cloud_function_never_invoked": {
        "enabled": True,
        "no_invocations_threshold_days": 30,
        "description": "GCP Cloud Functions (1st & 2nd gen) with 0 invocations for 30+ days - delete unused functions 💰💰 P1",
    },
    "gcp_cloud_function_idle_min_instances": {
        "enabled": True,
        "low_invocations_per_day": 10,
        "lookback_days": 14,
        "description": "GCP Cloud Functions 2nd gen with min_instances > 0 but <10 invocations/day - reduce to 0 💰💰💰 P1",
    },
    "gcp_cloud_function_memory_overprovisioning": {
        "enabled": True,
        "memory_utilization_threshold": 0.50,
        "lookback_days": 14,
        "description": "GCP Cloud Functions with <50% memory utilization - right-size memory allocation 💰💰 P1",
    },
    "gcp_cloud_function_excessive_timeout": {
        "enabled": True,
        "timeout_ratio_threshold": 3.0,
        "lookback_days": 14,
        "description": "GCP Cloud Functions with timeout > 3x avg execution time - reduce timeout 💰 P2",
    },
    "gcp_cloud_function_1st_gen_expensive": {
        "enabled": True,
        "cost_savings_threshold_pct": 20.0,
        "lookback_days": 14,
        "description": "GCP Cloud Functions 1st gen that would be 20%+ cheaper in 2nd gen - migrate 💰💰 P1",
    },
    "gcp_cloud_function_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner"],
        "description": "GCP Cloud Functions missing required labels (environment, owner) - add labels for governance 🏷️ P2",
    },
    "gcp_cloud_function_excessive_max_instances": {
        "enabled": True,
        "max_instances_threshold": 100,
        "description": "GCP Cloud Functions 2nd gen with max_instances > 100 - runaway cost risk, add rate limiting 💰💰💰 P1",
    },
    "gcp_cloud_function_cold_start_over_optimization": {
        "enabled": True,
        "cold_start_cost_threshold": 50.0,
        "lookback_days": 14,
        "description": "GCP Cloud Functions 2nd gen with min_instances for cold starts only - use Cloud Scheduler warm-up instead 💰💰 P1",
    },
    "gcp_cloud_function_duplicate": {
        "enabled": True,
        "description": "GCP Cloud Functions with duplicate code source (same hash) - consolidate functions 💰💰 P2",
    },
    "gcp_cloud_function_excessive_concurrency": {
        "enabled": True,
        "lookback_days": 14,
        "description": "GCP Cloud Functions 2nd gen with concurrency=1 (suboptimal) - increase concurrency for fast functions 💰💰 P1",
    },
    # GCP Cloud Storage Buckets Detection Rules
    "gcp_cloud_storage_empty": {
        "enabled": True,
        "age_threshold_days": 30,
        "description": "GCP Cloud Storage buckets empty (0 objects) for 30+ days - delete unused buckets 💰💰 P1",
    },
    "gcp_cloud_storage_wrong_class": {
        "enabled": True,
        "lookback_days": 90,
        "min_size_gb": 1.0,
        "description": "GCP Cloud Storage objects in STANDARD class but rarely accessed - move to NEARLINE/COLDLINE/ARCHIVE for 50-94% savings 💰💰💰 P0",
    },
    "gcp_cloud_storage_versioning_waste": {
        "enabled": True,
        "min_noncurrent_versions": 10,
        "description": "GCP Cloud Storage buckets with versioning but no noncurrent version cleanup policy - 200-500% storage waste 💰💰💰 P0",
    },
    "gcp_cloud_storage_incomplete_uploads": {
        "enabled": True,
        "description": "GCP Cloud Storage buckets without abort incomplete multipart upload policy - ~2% waste from abandoned uploads 💰💰 P2",
    },
    "gcp_cloud_storage_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "description": "GCP Cloud Storage buckets missing required labels (environment, owner, cost-center) - add labels for governance 🏷️ P2",
    },
    "gcp_cloud_storage_never_accessed": {
        "enabled": True,
        "min_age_days": 90,
        "min_size_gb": 1.0,
        "description": "GCP Cloud Storage objects with 0 GET operations since creation (90+ days) - delete or archive unused data 💰💰💰 P1",
    },
    "gcp_cloud_storage_no_lifecycle": {
        "enabled": True,
        "min_size_gb": 10.0,
        "description": "GCP Cloud Storage buckets without lifecycle policy - 30-60% potential savings from automatic optimization 💰💰💰 P1",
    },
    "gcp_cloud_storage_duplicates": {
        "enabled": True,
        "min_size_gb": 0.1,
        "description": "GCP Cloud Storage duplicate objects (same MD5 hash) - 10-20% typical duplication waste 💰💰 P1",
    },
    "gcp_cloud_storage_autoclass_misconfig": {
        "enabled": True,
        "min_size_gb": 100.0,
        "max_size_gb_disable": 10.0,
        "description": "GCP Cloud Storage Autoclass misconfiguration - enable for >100GB buckets, disable for <10GB 💰💰💰 P1",
    },
    "gcp_cloud_storage_excessive_redundancy": {
        "enabled": True,
        "min_size_gb": 50.0,
        "description": "GCP Cloud Storage multi-region/dual-region for dev/test data - move to regional for 23-30% savings 💰💰💰 P1",
    },
    # GCP Cloud Filestore Detection Rules
    "gcp_filestore_underutilized": {
        "enabled": True,
        "utilization_threshold": 0.30,
        "lookback_days": 14,
        "description": "GCP Filestore instances with <30% capacity utilization for 14+ days - downsize to save 50-80% 💰💰💰 P0",
    },
    "gcp_filestore_wrong_tier": {
        "enabled": True,
        "description": "GCP Filestore Enterprise tier for dev/test environments - migrate to Zonal for 70% savings 💰💰💰 P0",
    },
    "gcp_filestore_idle": {
        "enabled": True,
        "lookback_days": 7,
        "max_connections": 0,
        "max_total_iops": 10,
        "description": "GCP Filestore instances with 0 connections + minimal I/O for 7+ days - delete unused instances 💰💰💰 P1",
    },
    "gcp_filestore_overprovisioned": {
        "enabled": True,
        "utilization_threshold": 0.10,
        "lookback_days": 30,
        "description": "GCP Filestore instances with <10% capacity utilization for 30+ days - severe overprovisioning 💰💰💰 P0",
    },
    "gcp_filestore_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "description": "GCP Filestore instances missing required labels (environment, owner, cost-center) - add labels for governance 🏷️ P2",
    },
    "gcp_filestore_no_backup_policy": {
        "enabled": True,
        "description": "GCP Filestore instances without backup policy configured - risk + potential backup cost waste 💰💰 P2",
    },
    "gcp_filestore_legacy_tier": {
        "enabled": True,
        "description": "GCP Filestore using legacy Basic HDD tier - migrate to Zonal for 10% savings (same performance) 💰💰 P1",
    },
    "gcp_filestore_multi_share_consolidation": {
        "enabled": True,
        "description": "GCP Filestore Enterprise tier with ≤2 shares - replace with separate Zonal instances for 50-70% savings 💰💰💰 P1",
    },
    "gcp_filestore_snapshot_waste": {
        "enabled": True,
        "min_age_days": 90,
        "description": "GCP Filestore old snapshots (90+ days) never restored - delete to save backup storage costs 💰💰 P1",
    },
    "gcp_filestore_wrong_nfs_protocol": {
        "enabled": True,
        "description": "GCP Filestore using NFSv3 instead of NFSv4.1 - upgrade for better performance (no cost change) ⚡ P3",
    },
    # =================================================================
    # GCP CLOUD SQL DETECTION RULES (10 scenarios)
    # =================================================================
    "cloud_sql_stopped": {
        "enabled": True,
        "min_age_days": 30,
        "confidence_medium_days": 30,
        "confidence_high_days": 60,
        "confidence_critical_days": 90,
        "description": "GCP Cloud SQL instance stopped >30 days - paying storage+backups only ($29-145/month) 💰💰💰💰 P0",
    },
    "cloud_sql_idle": {
        "enabled": True,
        "lookback_days": 14,
        "min_connections_threshold": 0.0,
        "description": "GCP Cloud SQL instance idle - 0 connections 14+ days, 100% waste ($92-369/month) 💰💰💰💰 P0",
    },
    "cloud_sql_overprovisioned": {
        "enabled": True,
        "cpu_threshold": 30.0,
        "memory_threshold": 40.0,
        "lookback_days": 14,
        "min_savings_threshold": 20.0,
        "description": "GCP Cloud SQL over-provisioned - CPU<30% & Memory<40%, downgrade to save ($92-184/month) 💰💰💰 P1",
    },
    "cloud_sql_old_machine_type": {
        "enabled": True,
        "old_tiers": ["db-n1"],
        "preferred_tier_type": "db-custom",
        "min_savings_threshold": 10.0,
        "description": "GCP Cloud SQL old tier db-n1 - migrate to db-custom for -45% cost ($41-82/month savings) 💰💰 P2",
    },
    "cloud_sql_devtest_247": {
        "enabled": True,
        "min_uptime_days": 7,
        "business_hours_per_week": 60,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Cloud SQL dev/test 24/7 - schedule for 64% savings ($59/month typical) 💰💰 P2",
    },
    "cloud_sql_unused_replicas": {
        "enabled": True,
        "lookback_days": 14,
        "min_queries_threshold": 0,
        "description": "GCP Cloud SQL read replica unused - 0 queries 14+ days, 100% waste ($92-150/month) 💰💰💰💰 P0",
    },
    "cloud_sql_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "GCP Cloud SQL missing required labels - 5% governance waste 💰 P3",
    },
    "cloud_sql_zero_io": {
        "enabled": True,
        "lookback_days": 14,
        "min_age_days": 7,
        "zero_io_threshold": 0,
        "description": "GCP Cloud SQL zero I/O - empty database unused 14+ days ($121/month typical) 💰💰💰💰 P0",
    },
    "cloud_sql_storage_overprovisioned": {
        "enabled": True,
        "free_space_threshold": 80.0,
        "safety_buffer": 1.30,
        "min_savings_threshold": 5.0,
        "lookback_days": 14,
        "description": "GCP Cloud SQL storage over-provisioned - >80% free space, reduce for savings ($232/month typical) 💰💰💰 P1",
    },
    "cloud_sql_unnecessary_ha": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Cloud SQL unnecessary HA on dev/test - disable for +100% savings ($184/month typical) 💰💰💰💰 P0",
    },
    # =================================================================
    # GCP CLOUD SPANNER DETECTION RULES (10 scenarios)
    # =================================================================
    "cloud_spanner_underutilized": {
        "enabled": True,
        "cpu_threshold": 30.0,
        "target_cpu": 65.0,
        "lookback_days": 14,
        "min_savings_threshold": 100.0,
        "description": "GCP Cloud Spanner under-utilized - CPU<30% 14+ days, reduce PU for savings ($1,314/month typical) 💰💰💰 P1",
    },
    "cloud_spanner_unnecessary_multiregional": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "single_region_threshold_pct": 90.0,
        "description": "GCP Cloud Spanner unnecessary multi-regional - dev/test or >90% single region, 3.3x cost waste ($4,799/month) 💰💰💰💰 P0",
    },
    "cloud_spanner_devtest_overprovisioned": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "node_threshold": 1000,
        "recommended_pu": 300,
        "description": "GCP Cloud Spanner dev/test over-provisioned - ≥1 node for dev/test, use 300 PU ($1,774/month waste) 💰💰💰 P1",
    },
    "cloud_spanner_idle": {
        "enabled": True,
        "lookback_days": 14,
        "zero_requests_threshold": 0,
        "description": "GCP Cloud Spanner idle - 0 API requests 14+ days, 100% waste ($727/month typical) 💰💰💰💰 P0",
    },
    "cloud_spanner_pu_suboptimal": {
        "enabled": True,
        "pu_granularity": 100,
        "node_granularity": 1000,
        "min_savings_threshold": 50.0,
        "description": "GCP Cloud Spanner suboptimal PU config - nodes have 1000 PU granularity, use PU for 100 PU flexibility ($263/month savings) 💰 P2",
    },
    "cloud_spanner_empty_databases": {
        "enabled": True,
        "min_age_days": 7,
        "description": "GCP Cloud Spanner empty databases - no tables/data, 100% waste ($663/month typical) 💰💰💰 P1",
    },
    "cloud_spanner_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "GCP Cloud Spanner missing required labels - 5% governance waste 💰 P3",
    },
    "cloud_spanner_low_cpu": {
        "enabled": True,
        "cpu_threshold": 20.0,
        "target_cpu": 65.0,
        "lookback_days": 14,
        "min_savings_threshold": 200.0,
        "description": "GCP Cloud Spanner very low CPU - <20% 14+ days, aggressive reduction opportunity ($2,497/month typical) 💰💰💰💰 P0",
    },
    "cloud_spanner_storage_overprovisioned": {
        "enabled": True,
        "storage_threshold_gb": 100,
        "growth_rate_threshold_pct": 5.0,
        "lookback_days": 30,
        "cloud_sql_alternative_cost_per_gb": 0.17,
        "description": "GCP Cloud Spanner small storage - <100GB & <5% growth, migrate to Cloud SQL for savings ($585/month) 💰💰 P2",
    },
    "cloud_spanner_excessive_backups": {
        "enabled": True,
        "devtest_retention_days": 90,
        "prod_retention_days": 365,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "description": "GCP Cloud Spanner excessive backup retention - >90d dev/test or >365d prod ($100/month typical) 💰 P3",
    },
    # =================================================================
    # GCP CLOUD FIRESTORE DETECTION RULES (10 scenarios)
    # =================================================================
    "firestore_idle": {
        "enabled": True,
        "days_idle_threshold": 30,
        "min_savings_threshold": 5.0,
        "description": "GCP Cloud Firestore idle - 0 API requests 30+ days, 100% waste ($9-170/month typical) 💰💰💰💰 P0",
    },
    "firestore_unused_indexes": {
        "enabled": True,
        "days_lookback": 30,
        "min_savings_threshold": 2.0,
        "description": "GCP Cloud Firestore unused indexes - never used, storage waste + slower writes 💰💰💰 P1",
    },
    "firestore_missing_ttl": {
        "enabled": True,
        "ttl_threshold_days": 90,
        "min_savings_threshold": 10.0,
        "description": "GCP Cloud Firestore missing TTL policies - expired data not auto-deleted ($500-5k/year) 💰💰💰 P1",
    },
    "firestore_over_indexing": {
        "enabled": True,
        "max_auto_indexes_threshold": 50,
        "min_savings_threshold": 20.0,
        "description": "GCP Cloud Firestore over-indexing - too many automatic indexes ($1-10k/year) 💰💰 P2",
    },
    "firestore_empty_collections": {
        "enabled": True,
        "min_savings_threshold": 5.0,
        "description": "GCP Cloud Firestore empty collections - 0 documents with indexes ($50-500/year) 💰💰 P2",
    },
    "firestore_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "GCP Cloud Firestore missing required labels - 5% governance waste 💰 P3",
    },
    "firestore_old_backups": {
        "enabled": True,
        "retention_threshold_days": 90,
        "min_savings_threshold": 5.0,
        "description": "GCP Cloud Firestore old backups - excessive retention >90 days ($100-1k/year) 💰 P3",
    },
    "firestore_inefficient_queries": {
        "enabled": True,
        "min_savings_threshold": 50.0,
        "description": "GCP Cloud Firestore inefficient queries - N+1 problem, sequential reads ($500-8k/year) 💰💰💰 P1",
    },
    "firestore_unnecessary_composite": {
        "enabled": True,
        "days_lookback": 30,
        "min_savings_threshold": 10.0,
        "description": "GCP Cloud Firestore unnecessary composite indexes - unused custom indexes ($200-3k/year) 💰💰 P2",
    },
    "firestore_wrong_mode": {
        "enabled": True,
        "description": "GCP Cloud Firestore wrong mode - Native vs Datastore mismatch (migration awareness) ⚠️ P3",
    },
    # =================================================================
    # GCP CLOUD BIGTABLE DETECTION RULES (10 scenarios)
    # =================================================================
    "bigtable_underutilized": {
        "enabled": True,
        "cpu_threshold": 65.0,
        "target_cpu": 65.0,
        "lookback_days": 14,
        "min_savings_threshold": 100.0,
        "description": "GCP Cloud Bigtable under-utilized - CPU<65% 14+ days, reduce nodes ($1,422/month typical) 💰💰💰 P1",
    },
    "bigtable_unnecessary_multicluster": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "min_savings_threshold": 200.0,
        "description": "GCP Cloud Bigtable unnecessary multi-cluster - dev/test with replication, double node cost ($2,844/month) 💰💰💰💰 P0",
    },
    "bigtable_unnecessary_ssd": {
        "enabled": True,
        "throughput_threshold": 500,
        "min_savings_threshold": 100.0,
        "description": "GCP Cloud Bigtable unnecessary SSD - cold data on SSD, 6.5x storage waste ($2,184/month) 💰💰💰💰 P0",
    },
    "bigtable_devtest_overprovisioned": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "recommended_nodes": 1,
        "min_savings_threshold": 100.0,
        "description": "GCP Cloud Bigtable dev/test over-provisioned - >1 node for dev/test ($948/month waste) 💰💰💰 P1",
    },
    "bigtable_idle": {
        "enabled": True,
        "days_idle_threshold": 14,
        "min_savings_threshold": 50.0,
        "description": "GCP Cloud Bigtable idle - 0 requests 14+ days, 100% waste ($506/month typical) 💰💰💰💰 P0",
    },
    "bigtable_empty_tables": {
        "enabled": True,
        "min_savings_threshold": 50.0,
        "description": "GCP Cloud Bigtable empty tables - no data, unused infrastructure ($474/month typical) 💰💰💰 P1",
    },
    "bigtable_untagged": {
        "enabled": True,
        "required_labels": ["environment", "owner", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "GCP Cloud Bigtable missing required labels - 5% governance waste 💰 P3",
    },
    "bigtable_low_cpu": {
        "enabled": True,
        "low_cpu_threshold": 30.0,
        "target_cpu": 65.0,
        "lookback_days": 14,
        "min_savings_threshold": 200.0,
        "description": "GCP Cloud Bigtable very low CPU - <30% 14+ days, aggressive reduction ($2,370/month typical) 💰💰💰💰 P0",
    },
    "bigtable_storage_type_suboptimal": {
        "enabled": True,
        "high_throughput_threshold": 5000,
        "description": "GCP Cloud Bigtable storage type suboptimal - HDD with high throughput needs (performance risk) 💰💰 P2",
    },
    "bigtable_zero_read_tables": {
        "enabled": True,
        "days_lookback": 30,
        "min_savings_threshold": 10.0,
        "description": "GCP Cloud Bigtable tables with zero reads - 30+ days unused tables, storage waste 💰💰 P2",
    },
    # GCP MEMORYSTORE REDIS/MEMCACHED DETECTION RULES (10 scenarios)
    # Impact: $10,000-$50,000/year per organization
    # Documentation: docs/gcp/GCP_MEMORYSTORE_SCENARIOS_100.md
    "memorystore_redis_idle": {
        "enabled": True,
        "days_idle_threshold": 30,
        "min_savings_threshold": 50.0,
        "description": "GCP Memorystore Redis idle - 0 connections/ops 30+ days, 100% waste ($292-1,752/month) 💰💰💰💰💰 P0 [40% impact]",
    },
    "memorystore_redis_overprovisioned": {
        "enabled": True,
        "usage_threshold": 0.30,
        "days": 30,
        "min_savings_threshold": 50.0,
        "description": "GCP Memorystore Redis over-provisioned - memory <30% 30+ days, 70% capacity waste ($204-1,226/month) 💰💰💰💰 P1 [25% impact]",
    },
    "memorystore_redis_low_hit_rate": {
        "enabled": True,
        "hit_rate_threshold": 0.50,
        "days": 7,
        "min_savings_threshold": 50.0,
        "description": "GCP Memorystore Redis low hit rate - <50% hit rate, ineffective cache + backend overload ($3k-15k/year) 💰💰💰💰💰 P0 [30% impact]",
    },
    "memorystore_redis_wrong_tier": {
        "enabled": True,
        "min_savings_threshold": 50.0,
        "description": "GCP Memorystore Redis wrong tier - Standard HA for dev/test, 3x more expensive ($584/month waste) 💰💰💰 P2 [15% impact]",
    },
    "memorystore_redis_wrong_eviction": {
        "enabled": True,
        "description": "GCP Memorystore Redis wrong eviction - volatile-lru for caching, causes OOM + upsizing ($146-876/month) 💰💰💰 P2 [10% impact]",
    },
    "memorystore_redis_no_cud": {
        "enabled": True,
        "min_savings_threshold": 50.0,
        "description": "GCP Memorystore Redis no CUD - instances ≥5GB without discount, missing 20-40% savings ($117-701/month) 💰💰 P3 [5% impact]",
    },
    "memorystore_redis_untagged": {
        "enabled": True,
        "required_labels": ["environment", "team", "cost_center"],
        "description": "GCP Memorystore Redis missing labels - no environment/team/cost_center, impossible cost allocation 💰💰 P3 [3% impact]",
    },
    "memorystore_redis_high_connection_churn": {
        "enabled": True,
        "days": 7,
        "min_savings_threshold": 20.0,
        "description": "GCP Memorystore Redis high connection churn - repeated short connections, 5-10% CPU overhead ($29-175/month) 💰💰💰💰 P2 [8% impact]",
    },
    "memorystore_redis_wrong_size": {
        "enabled": True,
        "description": "GCP Memorystore Redis wrong size - Basic >100GB or Standard <5GB, suboptimal sizing ($29-88/month) 💰💰💰 P2 [5% impact]",
    },
    "memorystore_redis_cross_zone_traffic": {
        "enabled": True,
        "description": "GCP Memorystore Redis cross-zone traffic - clients in different zone, $0.01/GB fees ($72/month per 10TB) 💰💰💰 P3 [3% impact]",
    },
    # GCP BIGQUERY ANALYTICS DETECTION RULES (10 scenarios)
    # Impact: $20,000-$100,000/year per organization
    # Documentation: docs/gcp/GCP_BIGQUERY_SCENARIOS_100.md
    "bigquery_never_queried_tables": {
        "enabled": True,
        "never_queried_days": 90,
        "min_size_gb": 1.0,
        "exclude_datasets": ['logs', 'temp'],
        "description": "BigQuery never queried tables - 90+ days unused, 100% storage waste ($20-2,000/month) 💰💰💰💰💰 P0 [40% impact]",
    },
    "bigquery_active_storage_waste": {
        "enabled": True,
        "days_since_modified_threshold": 90,
        "min_size_gb": 1.0,
        "description": "BigQuery active storage waste - >90 days unmodified, should be long-term (50% overpay) ($10-1,000/month) 💰💰💰💰 P1 [25% impact]",
    },
    "bigquery_empty_datasets": {
        "enabled": True,
        "min_age_days": 30,
        "description": "BigQuery empty datasets - 0 tables 30+ days, abandoned projects 💰💰 P2 [5% impact]",
    },
    "bigquery_no_expiration": {
        "enabled": True,
        "temp_name_patterns": ['temp', 'tmp', 'staging', 'stg', 'test', 'scratch', 'backup'],
        "intended_lifetime_days": 30,
        "min_age_days": 7,
        "description": "BigQuery no expiration - temp/staging tables without expiration, accumulation waste ($100-500/month) 💰💰💰💰 P1 [20% impact]",
    },
    "bigquery_unpartitioned_large_tables": {
        "enabled": True,
        "min_size_tb": 1.0,
        "full_scan_threshold": 0.5,
        "estimated_partition_reduction": 0.90,
        "description": "BigQuery unpartitioned large tables - >1TB without partitioning, 90% query waste ($100-5,000/month) 💰💰💰💰💰 P0 [35% impact]",
    },
    "bigquery_unclustered_large_tables": {
        "enabled": True,
        "min_size_gb": 100.0,
        "clustering_reduction": 0.40,
        "min_queries_per_month": 10,
        "description": "BigQuery unclustered large tables - >100GB without clustering, 40% query waste ($50-1,000/month) 💰💰💰 P1 [15% impact]",
    },
    "bigquery_untagged_datasets": {
        "enabled": True,
        "required_labels": ['environment', 'owner', 'cost-center'],
        "governance_waste_pct": 0.05,
        "description": "BigQuery untagged datasets - missing labels (environment/owner/cost-center), 5% governance waste 💰💰 P3 [5% impact]",
    },
    "bigquery_expensive_queries": {
        "enabled": True,
        "expensive_query_tb_threshold": 10.0,
        "lookback_days": 30,
        "optimization_reduction": 0.70,
        "description": "BigQuery expensive queries - >10TB scanned, 70% optimization potential ($100-2,000/month) 💰💰💰💰💰 P0 [30% impact]",
    },
    "bigquery_ondemand_vs_flatrate": {
        "enabled": True,
        "flatrate_baseline_cost": 2000.0,
        "min_savings_threshold": 300.0,
        "max_variance_threshold": 0.30,
        "description": "BigQuery on-demand vs flat-rate - >$2k/month on-demand with stable workload ($300-1,500/month savings) 💰💰💰💰 P1 [10% impact]",
    },
    "bigquery_unused_materialized_views": {
        "enabled": True,
        "lookback_days": 30,
        "refresh_scan_percentage": 0.10,
        "description": "BigQuery unused materialized views - never queried 30+ days, storage + refresh waste ($10-500/month) 💰💰💰 P2 [5% impact]",
    },
    # GCP DATAPROC CLUSTERS DETECTION RULES (10 scenarios)
    # Impact: $20,000-$100,000/year per organization (avg $2,345/cluster/year)
    # Documentation: docs/gcp/GCP_DATAPROC_CLUSTERS_SCENARIOS_100.md
    "dataproc_cluster_idle": {
        "enabled": True,
        "min_idle_days": 14,
        "check_job_history": True,
        "description": "Dataproc cluster idle - RUNNING with no jobs 14+ days, 100% waste ($476/month typical) 💰💰💰💰💰 P0 [40% impact]",
    },
    "dataproc_cluster_stopped": {
        "enabled": True,
        "min_stopped_days": 30,
        "include_stopped_clusters": True,
        "description": "Dataproc cluster stopped - persistent disks 30+ days, disk costs only ($60/month) 💰💰 P1 [10% impact]",
    },
    "dataproc_cluster_no_autoscaling": {
        "enabled": True,
        "prod_environments": ["prod", "production", "prd"],
        "min_age_days": 30,
        "min_worker_count": 2,
        "description": "Dataproc production without autoscaling - 40% worker savings potential ($219/month) 💰💰💰💰 P1 [25% impact]",
    },
    "dataproc_cluster_single_node_prod": {
        "enabled": True,
        "prod_environments": ["prod", "production", "prd"],
        "min_age_days": 7,
        "description": "Dataproc single-node in production - no HA, single point of failure 💰💰💰 P2 [5% impact]",
    },
    "dataproc_cluster_unnecessary_ssd": {
        "enabled": True,
        "dev_environments": ["dev", "test", "staging", "qa", "development", "sandbox"],
        "min_age_days": 30,
        "description": "Dataproc SSD in dev/test - 76% disk savings with pd-standard ($195/month) 💰💰💰💰 P1 [15% impact]",
    },
    "dataproc_cluster_no_scheduled_delete": {
        "enabled": True,
        "min_age_days": 7,
        "recommended_idle_ttl": 3600,
        "recommended_max_age": 14,
        "description": "Dataproc without TTL - risk of forgotten clusters running indefinitely 💰💰💰 P2 [5% impact]",
    },
    "dataproc_cluster_low_cpu_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_cpu_threshold": 30.0,
        "description": "Dataproc low CPU utilization - <30% avg, downsize machine type ($328/month) 💰💰💰💰 P1 [20% impact]",
    },
    "dataproc_cluster_low_memory_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_memory_threshold": 30.0,
        "description": "Dataproc low memory utilization - <30% avg, highmem→standard ($197/month) 💰💰💰 P1 [15% impact]",
    },
    "dataproc_cluster_oversized_workers": {
        "enabled": True,
        "min_observation_days": 30,
        "max_container_utilization_threshold": 60.0,
        "min_reduction_threshold": 2,
        "description": "Dataproc oversized workers - low YARN utilization, reduce worker count ($632/month) 💰💰💰💰💰 P0 [30% impact]",
    },
    "dataproc_cluster_underutilized_hdfs": {
        "enabled": True,
        "min_observation_days": 30,
        "max_hdfs_utilization_threshold": 20.0,
        "min_disk_size_gb": 100,
        "description": "Dataproc HDFS under-utilized - <20% storage usage, reduce disk size ($80/month) 💰💰 P2 [10% impact]",
    },
    # GCP DATAFLOW JOBS DETECTION RULES (10 scenarios)
    # Impact: $50,000-$200,000/year per organization (avg $7,500/20 jobs/month)
    # Documentation: docs/gcp/GCP_DATAFLOW_JOBS_SCENARIOS_100.md
    "dataflow_job_failed_with_resources": {
        "enabled": True,
        "min_failed_days": 7,
        "check_active_workers": True,
        "description": "Dataflow job FAILED with active resources - 7+ days, 100% waste ($1,047/month typical) 💰💰💰💰💰 P0 [40% impact]",
    },
    "dataflow_streaming_job_idle": {
        "enabled": True,
        "min_idle_days": 14,
        "max_throughput_threshold": 10.0,
        "description": "Dataflow streaming job idle - throughput ~0, 14+ days ($141/month) 💰💰 P1 [15% impact]",
    },
    "dataflow_batch_without_flexrs": {
        "enabled": True,
        "min_job_count": 5,
        "min_age_days": 30,
        "exclude_time_critical": True,
        "description": "Dataflow batch without FlexRS - recurring jobs without 40% discount ($266/month savings) 💰💰💰💰 P1 [20% impact]",
    },
    "dataflow_oversized_disk": {
        "enabled": True,
        "max_recommended_disk_gb": 50,
        "min_age_days": 7,
        "check_shuffle_enabled": True,
        "description": "Dataflow oversized persistent disks - >50GB with Shuffle ($43/month) 💰💰 P2 [10% impact]",
    },
    "dataflow_no_max_workers": {
        "enabled": True,
        "min_age_days": 7,
        "recommended_max_workers": 50,
        "exclude_dev_jobs": True,
        "description": "Dataflow without max workers - autoscaling without limit, runaway cost risk 💰💰💰 P2 [5% impact]",
    },
    "dataflow_streaming_without_engine": {
        "enabled": True,
        "min_age_days": 14,
        "min_num_workers": 3,
        "description": "Dataflow streaming without Streaming Engine - 20-30% savings opportunity ($73/month) 💰💰💰 P1 [15% impact]",
    },
    "dataflow_job_low_cpu_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_cpu_threshold": 20.0,
        "description": "Dataflow low CPU utilization - <20% avg, downsize machine type ($2,028/month) 💰💰💰💰💰 P0 [25% impact]",
    },
    "dataflow_job_low_throughput": {
        "enabled": True,
        "min_observation_days": 30,
        "min_throughput_per_worker_threshold": 100.0,
        "description": "Dataflow low throughput - excessive workers for workload ($3,038/month) 💰💰💰💰💰 P0 [30% impact]",
    },
    "dataflow_job_oversized_workers": {
        "enabled": True,
        "min_observation_days": 30,
        "max_cpu_utilization_threshold": 30.0,
        "min_reduction_threshold": 3,
        "description": "Dataflow oversized workers - too many workers for charge ($1,418/month) 💰💰💰💰 P1 [20% impact]",
    },
    "dataflow_streaming_high_backlog": {
        "enabled": True,
        "min_observation_days": 14,
        "max_backlog_threshold": 1073741824,
        "max_system_lag_seconds": 300,
        "description": "Dataflow high persistent backlog - pipeline inefficiency, qualitative alert 💰💰💰 P2 [10% impact]",
    },
    # GCP VERTEX AI ENDPOINTS DETECTION RULES (10 scenarios)
    # Impact: $30,000-$150,000/year per organization (avg $500-3,000/endpoint/month)
    # Documentation: docs/gcp/GCP_VERTEX_AI_SCENARIOS_100.md
    "vertex_ai_zero_predictions": {
        "enabled": True,
        "zero_predictions_days": 30,
        "min_age_days": 7,
        "min_cost_threshold": 50.0,
        "description": "Vertex AI endpoint (0 predictions 30+ days) - 100% waste ($56-1,072/month) 💰💰💰💰💰 P0 [30-40% impact]",
    },
    "vertex_ai_idle_endpoints": {
        "enabled": True,
        "idle_threshold_predictions_per_day": 10.0,
        "lookback_days": 30,
        "batch_cost_threshold_pct": 0.10,
        "description": "Vertex AI idle endpoint (<10 predictions/day) - batch 96% cheaper ($107/month waste) 💰💰💰💰 P1 [15-20% impact]",
    },
    "vertex_ai_gpu_waste": {
        "enabled": True,
        "gpu_utilization_threshold": 30.0,
        "lookback_days": 14,
        "min_gpu_cost_threshold": 100.0,
        "description": "Vertex AI GPU waste (<30% utilization) - CPU sufficient ($350-1,460/month) 💰💰💰💰💰 P0 [20-25% impact]",
    },
    "vertex_ai_overprovisioned_machines": {
        "enabled": True,
        "cpu_threshold": 10.0,
        "lookback_days": 14,
        "min_savings_threshold": 50.0,
        "description": "Vertex AI overprovisioned (<10% CPU) - downgrade machine ($112/month waste) 💰💰💰💰 P1 [10-15% impact]",
    },
    "vertex_ai_devtest_247": {
        "enabled": True,
        "devtest_labels": ["dev", "test", "staging", "development"],
        "recommended_hours_per_day": 8,
        "recommended_days_per_month": 22,
        "description": "Vertex AI dev/test 24/7 - should be 8h/day ($85/month waste) 💰💰💰 P2 [10% impact]",
    },
    "vertex_ai_old_model_versions": {
        "enabled": True,
        "old_model_threshold_days": 180,
        "governance_waste_pct": 0.05,
        "description": "Vertex AI old model (180+ days) - quality/performance risk ($23/month governance) 💰💰 P2 [5% impact]",
    },
    "vertex_ai_untagged_endpoints": {
        "enabled": True,
        "required_labels": ["environment", "owner", "model", "cost-center"],
        "governance_waste_pct": 0.05,
        "description": "Vertex AI untagged endpoint - missing labels ($5-50/month governance) 💰 P3 [5% impact]",
    },
    "vertex_ai_unused_traffic_split": {
        "enabled": True,
        "min_traffic_split_age_days": 7,
        "overhead_waste_pct": 0.02,
        "description": "Vertex AI traffic split 0% - A/B test completed ($9/month overhead) 💰💰💰 P2 [3-5% impact]",
    },
    "vertex_ai_failed_training_jobs": {
        "enabled": True,
        "lookback_days": 30,
        "repeated_failure_threshold": 3,
        "min_cost_threshold": 5.0,
        "description": "Vertex AI failed training (3+ same errors) - recurring issues ($3-50/month) 💰💰💰💰 P1 [5-10% impact]",
    },
    "vertex_ai_unused_feature_store": {
        "enabled": True,
        "lookback_days": 30,
        "min_age_days": 7,
        "min_storage_gb": 1.0,
        "description": "Vertex AI feature store unused (0 requests 30+ days) - storage waste ($70-500/month) 💰💰 P2 [3-5% impact]",
    },
    # GCP AI PLATFORM NOTEBOOKS / VERTEX AI WORKBENCH DETECTION RULES (10 scenarios)
    # Impact: $18,500+/year per organization (avg $85-2,679/instance/month)
    # Documentation: docs/gcp/GCP_AI_PLATFORM_NOTEBOOKS_SCENARIOS_100.md
    "notebook_instance_stopped": {
        "enabled": True,
        "min_stopped_days": 30,
        "min_age_days": 7,
        "description": "Notebook instance stopped 30+ days - disk waste ($40-170/month) 💰💰 P1 [10-15% impact]",
    },
    "notebook_instance_idle_no_shutdown": {
        "enabled": True,
        "min_age_days": 7,
        "recommended_idle_timeout_minutes": 60,
        "description": "Notebook instance without idle shutdown - 30% off-hours waste risk ($222/month) 💰💰💰 P1 [15-20% impact]",
    },
    "notebook_instance_running_no_activity": {
        "enabled": True,
        "min_idle_days": 7,
        "max_cpu_threshold": 5.0,
        "description": "Notebook instance running with no activity 7+ days ($962/14 days) 💰💰💰💰 P0 [20-25% impact]",
    },
    "notebook_instance_gpu_attached_unused": {
        "enabled": True,
        "min_observation_days": 14,
        "max_gpu_utilization_threshold": 5.0,
        "description": "Notebook GPU attached but unused <5% utilization ($255-1,810/month) 💰💰💰💰💰 P0 [25-30% impact]",
    },
    "notebook_instance_oversized_machine_type": {
        "enabled": True,
        "max_cpu_utilization": 30.0,
        "max_memory_utilization": 30.0,
        "min_observation_days": 14,
        "description": "Notebook oversized machine type - CPU/RAM <30% ($219/month) 💰💰💰 P1 [10-15% impact]",
    },
    "notebook_instance_unnecessary_gpu_in_dev": {
        "enabled": True,
        "dev_environments": ["dev", "test", "staging", "qa", "development", "sandbox"],
        "min_age_days": 7,
        "description": "Notebook GPU in dev/test environment ($255-2,679/month waste) 💰💰💰💰💰 P0 [15-20% impact]",
    },
    "notebook_instance_low_cpu_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_cpu_threshold": 20.0,
        "description": "Notebook low CPU <20% avg 30 days - downsize machine ($485/month) 💰💰💰💰💰 P0 [10-15% impact]",
    },
    "notebook_instance_low_memory_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_memory_threshold": 30.0,
        "description": "Notebook low memory <30% avg 30 days - highmem→standard ($131/month) 💰💰 P1 [5-10% impact]",
    },
    "notebook_instance_low_gpu_utilization": {
        "enabled": True,
        "min_observation_days": 30,
        "max_gpu_utilization_threshold": 10.0,
        "description": "Notebook GPU low <10% duty cycle 30 days - detach GPU ($255-1,810/month) 💰💰💰 P1 [5-10% impact]",
    },
    "notebook_instance_oversized_disk": {
        "enabled": True,
        "min_observation_days": 30,
        "max_disk_utilization_threshold": 20.0,
        "disk_size_buffer_factor": 1.5,
        "description": "Notebook oversized disk <20% usage - reduce size ($127.50/month) 💰💰 P2 [3-5% impact]",
    },
    # ============================================================================
    # COST INTELLIGENCE HUB - GENERIC RESOURCE TYPES
    # These are simplified rules for Cost Intelligence Hub which scans ALL resources
    # (not just orphans) and uses generic resource types instead of granular scenarios.
    # ============================================================================
    "kendra_index": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon Kendra intelligent search index - Cost Intelligence Hub scan all indexes",
    },
    "cloudformation_stack": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS CloudFormation infrastructure as code stack - Cost Intelligence Hub scan all stacks",
    },
    "ec2_instance": {
        "enabled": True,
        "min_age_days": 3,
        "description": "EC2 compute instances - Cost Intelligence Hub scan all instances (running, stopped, etc.)",
    },
    "ebs_volume": {
        "enabled": True,
        "min_age_days": 3,
        "description": "EBS storage volumes - Cost Intelligence Hub scan all volumes (attached, unattached, etc.)",
    },
    "elastic_ip": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Elastic IP addresses - Cost Intelligence Hub scan all IPs (associated, unassociated)",
    },
    "rds_instance": {
        "enabled": True,
        "min_age_days": 3,
        "description": "RDS database instances - Cost Intelligence Hub scan all databases",
    },
    "load_balancer": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Load Balancers (ALB, NLB, CLB, GLB) - Cost Intelligence Hub scan all load balancers",
    },
    "nat_gateway": {
        "enabled": True,
        "min_age_days": 3,
        "description": "NAT Gateways - Cost Intelligence Hub scan all NAT gateways",
    },
    "snapshot": {
        "enabled": True,
        "min_age_days": 3,
        "description": "EBS snapshots - Cost Intelligence Hub scan all snapshots",
    },
    "eks_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon EKS Kubernetes clusters - Cost Intelligence Hub scan all clusters",
    },
    "lambda_function": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Lambda serverless functions - Cost Intelligence Hub scan all functions",
    },
    "dynamodb_table": {
        "enabled": True,
        "min_age_days": 3,
        "description": "DynamoDB NoSQL tables - Cost Intelligence Hub scan all tables",
    },
    "s3_bucket": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon S3 storage buckets - Cost Intelligence Hub scan all buckets",
    },
    "neptune_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon Neptune graph database clusters - Cost Intelligence Hub scan all clusters",
    },
    "msk_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon MSK (Kafka) clusters - Cost Intelligence Hub scan all clusters",
    },
    "sagemaker_endpoint": {
        "enabled": True,
        "min_age_days": 3,
        "description": "SageMaker ML model endpoints - Cost Intelligence Hub scan all endpoints",
    },
    "redshift_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon Redshift data warehouse clusters - Cost Intelligence Hub scan all clusters",
    },
    "elasticache_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "ElastiCache (Redis/Memcached) clusters - Cost Intelligence Hub scan all clusters",
    },
    "vpn_connection": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS VPN connections - Cost Intelligence Hub scan all VPN connections",
    },
    "fargate_task": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Fargate serverless container tasks - Cost Intelligence Hub scan all tasks",
    },
    "kinesis_stream": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon Kinesis data streams - Cost Intelligence Hub scan all streams",
    },
    "fsx_file_system": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon FSx file systems (Lustre, Windows, NetApp, OpenZFS) - Cost Intelligence Hub",
    },
    "opensearch_domain": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon OpenSearch Service domains (Elasticsearch) - Cost Intelligence Hub",
    },
    "api_gateway": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS API Gateway REST/HTTP/WebSocket APIs - Cost Intelligence Hub",
    },
    "ecs_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon ECS container orchestration clusters - Cost Intelligence Hub",
    },
    "cloudwatch_log_group": {
        "enabled": True,
        "min_age_days": 3,
        "description": "CloudWatch Logs log groups - Cost Intelligence Hub scan all log groups",
    },
    "vpc_endpoint": {
        "enabled": True,
        "min_age_days": 3,
        "description": "VPC endpoints (Interface, Gateway, Gateway Load Balancer) - Cost Intelligence Hub",
    },
    "transit_gateway_attachment": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Transit Gateway attachments - Cost Intelligence Hub scan all attachments",
    },
    "global_accelerator": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Global Accelerator instances - Cost Intelligence Hub scan all accelerators",
    },
    "documentdb_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon DocumentDB (MongoDB-compatible) clusters - Cost Intelligence Hub",
    },
    "ecr_repository": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon ECR (Elastic Container Registry) repositories - Cost Intelligence Hub",
    },
    "sns_topic": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon SNS (Simple Notification Service) topics - Cost Intelligence Hub",
    },
    "sqs_queue": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon SQS (Simple Queue Service) queues - Cost Intelligence Hub",
    },
    "secrets_manager_secret": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Secrets Manager secrets - Cost Intelligence Hub scan all secrets",
    },
    "backup_vault": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Backup vaults - Cost Intelligence Hub scan all backup vaults",
    },
    "app_runner_service": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS App Runner container services - Cost Intelligence Hub scan all services",
    },
    "emr_cluster": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon EMR (Elastic MapReduce) big data clusters - Cost Intelligence Hub",
    },
    "sagemaker_notebook": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon SageMaker notebook instances - Cost Intelligence Hub scan all notebooks",
    },
    "transfer_family_server": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Transfer Family SFTP/FTPS/FTP servers - Cost Intelligence Hub",
    },
    "elastic_beanstalk_environment": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Elastic Beanstalk application environments - Cost Intelligence Hub",
    },
    "direct_connect_connection": {
        "enabled": True,
        "min_age_days": 3,
        "description": "AWS Direct Connect dedicated network connections - Cost Intelligence Hub",
    },
    "mq_broker": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon MQ message broker instances (ActiveMQ, RabbitMQ) - Cost Intelligence Hub",
    },
    "cloudfront_distribution": {
        "enabled": True,
        "min_age_days": 3,
        "description": "Amazon CloudFront CDN distributions - Cost Intelligence Hub scan all distributions",
    },
}


class DetectionRule(Base):
    """An organization's detection rule for one resource type.

    Shared by the organization's members; scans apply the rules of the
    account's organization. ``user_id`` is the member who last saved it.
    """

    __tablename__ = "detection_rules"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "resource_type",
            name="uq_detection_rules_organization_resource_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    resource_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
    )  # 'ebs_volume', 'elastic_ip', 'ebs_snapshot', etc.

    # Custom rules (JSONB for flexibility)
    # Example: {"enabled": true, "min_age_days": 14, "confidence_threshold_days": 45}
    rules: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="detection_rules")  # type: ignore

    def __repr__(self) -> str:
        """String representation."""
        return f"<DetectionRule {self.resource_type} for {self.organization_id}>"
