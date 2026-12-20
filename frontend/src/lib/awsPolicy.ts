/**
 * The IAM policy CutCosts asks AWS customers to attach. Single source of
 * truth for the connection screen, the in-app docs and the public
 * /security page, so what we publish is exactly what we request.
 *
 * Metadata only: no action here returns the content of customer data
 * (no s3:GetObject, no lambda:GetFunction, which returns the code).
 * S3 reads are limited to bucket configuration calls the scanner makes.
 */
export const AWS_POLICY_ACTIONS: readonly string[] = [
  "ec2:Describe*",
  "rds:Describe*",
  "s3:ListAllMyBuckets",
  "s3:ListBucket",
  "s3:ListBucketVersions",
  "s3:ListBucketMultipartUploads",
  "s3:GetBucketLocation",
  "s3:GetBucketTagging",
  "s3:GetBucketVersioning",
  "s3:GetLifecycleConfiguration",
  "s3:GetReplicationConfiguration",
  "s3:GetAccelerateConfiguration",
  "elasticloadbalancing:Describe*",
  "fsx:Describe*",
  "neptune:Describe*",
  "neptune:List*",
  "kafka:ListClusters",
  "kafka:ListClustersV2",
  "kafka:DescribeCluster",
  "kafka:DescribeClusterV2",
  "eks:ListClusters",
  "eks:DescribeCluster",
  "eks:ListNodegroups",
  "eks:DescribeNodegroup",
  "sagemaker:ListEndpoints",
  "sagemaker:DescribeEndpoint",
  "sagemaker:DescribeEndpointConfig",
  "redshift:DescribeClusters",
  "elasticache:DescribeCacheClusters",
  "elasticache:DescribeReplicationGroups",
  "globalaccelerator:ListAccelerators",
  "globalaccelerator:ListListeners",
  "globalaccelerator:ListEndpointGroups",
  "kinesis:ListStreams",
  "kinesis:DescribeStream",
  "kinesis:DescribeStreamSummary",
  "es:DescribeDomains",
  "es:ListDomainNames",
  "docdb:DescribeDBClusters",
  "docdb:DescribeDBInstances",
  "lambda:ListFunctions",
  "lambda:GetFunctionConfiguration",
  "lambda:GetProvisionedConcurrencyConfig",
  "dynamodb:ListTables",
  "dynamodb:DescribeTable",
  "dynamodb:DescribeTimeToLive",
  "ce:GetCostAndUsage",
  "ce:GetCostForecast",
  "cloudwatch:GetMetricStatistics",
  "cloudwatch:ListMetrics",
  "sts:GetCallerIdentity",
];

export const AWS_IAM_POLICY_JSON = JSON.stringify(
  {
    Version: "2012-10-17",
    Statement: [{ Effect: "Allow", Action: AWS_POLICY_ACTIONS, Resource: "*" }],
  },
  null,
  2
);
