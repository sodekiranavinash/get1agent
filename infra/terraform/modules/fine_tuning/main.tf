data "aws_caller_identity" "current" {}

locals {
  function_name   = "${var.name_prefix}-fine-tuning"
  account_id      = data.aws_caller_identity.current.account_id
  serving_region  = trimspace(var.serving_region) != "" ? trimspace(var.serving_region) : var.aws_region
  inference_image = trimspace(var.inference_image) != "" ? trimspace(var.inference_image) : "763104351884.dkr.ecr.${local.serving_region}.amazonaws.com/vllm:server-sagemaker-cuda-v2.11"

  endpoint_names = {
    for family in keys(var.endpoint_families) :
    family => "${var.name_prefix}-tuned-${family}"
  }
  endpoint_config_names = {
    for family in keys(var.endpoint_families) :
    family => "${var.name_prefix}-tuned-${family}-config"
  }
  base_component_names = {
    for family in keys(var.endpoint_families) :
    family => "${var.name_prefix}-${family}-base"
  }

  endpoint_arns = {
    for family in keys(var.endpoint_families) :
    family => "arn:aws:sagemaker:${local.serving_region}:${local.account_id}:endpoint/${local.endpoint_names[family]}"
  }
  base_component_arns = {
    for family in keys(var.endpoint_families) :
    family => "arn:aws:sagemaker:${local.serving_region}:${local.account_id}:inference-component/${local.base_component_names[family]}"
  }
  adapter_component_arn_pattern = "arn:aws:sagemaker:${local.serving_region}:${local.account_id}:inference-component/tune-*"

  # Worker Lambda: one explicit override per family (the Lambda environment has
  # a 4 KB map limit, not a 50-entry limit).
  family_env = merge(
    {
      for family in keys(var.endpoint_families) :
      "TUNING_ENDPOINT_${upper(family)}" => local.endpoint_names[family]
    },
    {
      for family in keys(var.endpoint_families) :
      "TUNING_BASE_COMPONENT_${upper(family)}" => local.base_component_names[family]
    },
  )

  # AgentCore runtime: endpoint_for()/base_component_for() derive the same
  # prefixed names from ONE env var. The runtime enforces a 50-variable map
  # limit, so we must not add per-family variables there.
  runtime_env = {
    TUNING_RESOURCE_PREFIX = var.name_prefix
    TUNING_SERVING_REGION  = local.serving_region
  }

  serving_instance_pools = [
    for index, instance_type in concat(
      [var.serving_instance_type],
      var.serving_fallback_instance_types,
      ) : {
      InstanceType = instance_type
      Priority     = index + 1
    }
  ]

  container_envs = {
    for family, cfg in var.endpoint_families : family => jsonencode(merge(
      {
        SM_VLLM_HOST                     = "0.0.0.0"
        SM_VLLM_MODEL                    = cfg.model_id
        SM_VLLM_ENABLE_LORA              = "true"
        SM_VLLM_MAX_LORA_RANK            = "16"
        SM_VLLM_MAX_LORAS                = "8"
        SM_VLLM_MAX_CPU_LORAS            = "32"
        VLLM_ALLOW_RUNTIME_LORA_UPDATING = "true"
        SM_VLLM_ENABLE_AUTO_TOOL_CHOICE  = "true"
        SM_VLLM_TOOL_CALL_PARSER         = cfg.tool_parser
        SM_VLLM_MAX_MODEL_LEN            = tostring(cfg.max_model_len)
        SM_VLLM_GPU_MEMORY_UTILIZATION   = "0.85"
      },
      cfg.chat_template != "" ? { SM_VLLM_CHAT_TEMPLATE = cfg.chat_template } : {},
      var.huggingface_token != "" ? { HF_TOKEN = var.huggingface_token } : {},
    ))
  }
}

# --- Worker Lambda -----------------------------------------------------------

module "worker" {
  source = "../lambda_function"

  name             = local.function_name
  tracing_mode     = var.enable_xray ? "Active" : "PassThrough"
  filename         = var.worker_zip
  source_code_hash = filebase64sha256(var.worker_zip)
  handler          = "handler.lambda_handler"
  runtime          = var.lambda_runtime
  layer_arns       = []

  # prepare() makes teacher/judge Bedrock calls; the cap is the Lambda ceiling.
  memory_size = 1024
  timeout     = 900

  dynamodb_table_arns = [var.dynamodb_table_arn]
  s3_bucket_arns      = [var.bucket_arn]
  bedrock_model_arns  = var.bedrock_model_arns

  environment = merge(
    local.runtime_env,
    local.family_env,
    {
      DYNAMODB_TABLE                   = var.dynamodb_table_name
      S3_BUCKET                        = var.bucket_name
      S3_REGION                        = var.aws_region
      BEDROCK_REGION                   = var.aws_region
      TUNING_MODE                      = "sagemaker"
      TUNING_TRAIN_IMAGE               = var.training_image
      TUNING_TRAIN_ROLE_ARN            = aws_iam_role.training.arn
      TUNING_TEACHER_MODEL             = var.teacher_model
      TUNING_JUDGE_MODEL               = var.judge_model
      TUNING_MAX_CHUNKS                = tostring(var.max_chunks)
      TUNING_STAGE_MIN_SECONDS         = tostring(var.stage_min_seconds)
      TUNING_MAX_RUNTIME_MINUTES       = tostring(var.max_runtime_minutes)
      TUNING_EVAL_WARM_TIMEOUT_SECONDS = "480"
      TUNING_SERVING_REGION            = local.serving_region
      TUNING_HF_TOKEN                  = var.huggingface_token
    },
  )
}

# --- SageMaker execution roles ------------------------------------------------

resource "aws_iam_role" "training" {
  name = "${var.name_prefix}-sagemaker-tuning"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "sagemaker.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = merge(var.tags, { Purpose = "fine-tuning-training" })
}

resource "aws_iam_role_policy" "training" {
  name = "${var.name_prefix}-sagemaker-tuning"
  role = aws_iam_role.training.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "TuningBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [var.bucket_arn]
        Condition = {
          StringLike = { "s3:prefix" = ["tuning/*"] }
        }
      },
      {
        Sid    = "TuningObjects"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:AbortMultipartUpload",
        ]
        Resource = ["${var.bucket_arn}/tuning/*"]
      },
      {
        Sid    = "TrainingLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = [
          "arn:aws:logs:${var.aws_region}:${local.account_id}:log-group:/aws/sagemaker/TrainingJobs*",
          "arn:aws:logs:${var.aws_region}:${local.account_id}:log-group:/aws/sagemaker/TrainingJobs*/*",
        ]
      },
      {
        Sid      = "PullDlcImage"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid    = "PullDlcImageLayers"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
        ]
        Resource = [
          "arn:aws:ecr:${var.aws_region}:763104351884:repository/huggingface-pytorch-training",
        ]
      },
    ]
  })
}

resource "aws_iam_role" "serving" {
  name = "${var.name_prefix}-sagemaker-tuning-serving"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "sagemaker.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = merge(var.tags, { Purpose = "fine-tuning-serving" })
}

resource "aws_iam_role_policy" "serving" {
  name = "${var.name_prefix}-sagemaker-tuning-serving"
  role = aws_iam_role.serving.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "TuningBucket"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [var.bucket_arn]
        Condition = {
          StringLike = { "s3:prefix" = ["tuning/*"] }
        }
      },
      {
        Sid    = "ReadAdapters"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:GetObjectAttributes",
        ]
        Resource = ["${var.bucket_arn}/tuning/*"]
      },
      {
        Sid    = "ServingLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = [
          "arn:aws:logs:${local.serving_region}:${local.account_id}:log-group:/aws/sagemaker/Endpoints*",
          "arn:aws:logs:${local.serving_region}:${local.account_id}:log-group:/aws/sagemaker/Endpoints*/*",
        ]
      },
      {
        Sid      = "PullInferenceImageToken"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*"
      },
      {
        Sid    = "PullInferenceImageLayers"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
        ]
        Resource = [
          "arn:aws:ecr:${local.serving_region}:763104351884:repository/vllm",
          "arn:aws:ecr:${local.serving_region}:763104351884:repository/djl-inference",
        ]
      },
    ]
  })
}

# The worker calls SageMaker on the caller side: start training jobs, manage
# adapter inference components, warm/cool base copies, and invoke endpoints for
# evaluation. `iam:PassRole` lets it hand the training role to SageMaker.
resource "aws_iam_role_policy" "worker_sagemaker" {
  name = "${var.name_prefix}-fine-tuning-sagemaker"
  role = module.worker.role_name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "TrainingJobs"
        Effect = "Allow"
        Action = [
          "sagemaker:CreateTrainingJob",
          "sagemaker:DescribeTrainingJob",
          "sagemaker:StopTrainingJob",
        ]
        Resource = [
          "arn:aws:sagemaker:${var.aws_region}:${local.account_id}:training-job/tune-*",
        ]
      },
      {
        Sid      = "PassTrainingRole"
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = aws_iam_role.training.arn
        Condition = {
          StringEquals = { "iam:PassedToService" = "sagemaker.amazonaws.com" }
        }
      },
      {
        Sid    = "InferenceComponents"
        Effect = "Allow"
        Action = [
          "sagemaker:CreateInferenceComponent",
          "sagemaker:DescribeInferenceComponent",
          "sagemaker:DeleteInferenceComponent",
          "sagemaker:UpdateInferenceComponentRuntimeConfig",
          "sagemaker:ListInferenceComponents",
        ]
        Resource = concat(
          values(local.base_component_arns),
          [local.adapter_component_arn_pattern],
          values(local.endpoint_arns),
        )
      },
      {
        Sid    = "EvaluateOnEndpoint"
        Effect = "Allow"
        Action = [
          "sagemaker:InvokeEndpoint",
          "sagemaker:InvokeEndpointWithResponseStream",
          "sagemaker:DescribeEndpoint",
        ]
        Resource = concat(
          values(local.endpoint_arns),
          values(local.base_component_arns),
          [local.adapter_component_arn_pattern],
        )
      },
    ]
  })
}

# --- Per-family serving endpoints + base inference components -----------------
# Terraform's AWS provider has no `aws_sagemaker_inference_component` resource,
# so each family's EndpointConfig -> Endpoint -> base InferenceComponent is a
# small CloudFormation stack. It uses ManagedInstanceScaling.MinInstanceCount=0
# and RuntimeConfig.CopyCount=0 so the endpoint costs $0 at rest.

resource "aws_cloudformation_stack" "family" {
  for_each = {
    for family, cfg in var.endpoint_families : family => cfg if var.enable_serving_endpoints
  }
  provider = aws.serving

  name = "${var.name_prefix}-tuning-${each.key}"

  template_body = templatefile("${path.module}/sagemaker_family.cfn.json", {
    endpoint_config_name = local.endpoint_config_names[each.key]
    endpoint_name        = local.endpoint_names[each.key]
    base_component_name  = local.base_component_names[each.key]
    execution_role_arn   = aws_iam_role.serving.arn
    instance_pools       = jsonencode(local.serving_instance_pools)
    inference_image      = local.inference_image
    container_env        = local.container_envs[each.key]
    tags = jsonencode([
      for key, value in merge(var.tags, {
        app     = "get1agent"
        feature = "fine-tuning"
        family  = each.key
      }) : { Key = key, Value = value }
    ])
  })

  timeout_in_minutes = 45
  on_failure         = "ROLLBACK"

  depends_on = [aws_iam_role_policy.serving]
  tags       = merge(var.tags, { Family = each.key })
}

# --- State machine: prepare -> train -> poll -> register -> evaluate ---------

resource "aws_cloudwatch_log_group" "sfn" {
  name              = "/aws/vendedlogs/states/${var.name_prefix}-fine-tuning"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_iam_role" "sfn" {
  name = "${var.name_prefix}-fine-tuning-sfn"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "states.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })

  tags = var.tags
}

resource "aws_iam_role_policy" "sfn" {
  name = "${var.name_prefix}-fine-tuning-sfn"
  role = aws_iam_role.sfn.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "InvokeWorker"
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = [module.worker.function_arn]
      },
      {
        Sid    = "Logging"
        Effect = "Allow"
        Action = [
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
          "logs:DescribeLogGroups",
        ]
        Resource = "*"
      },
      {
        Sid      = "XRayWrite"
        Effect   = "Allow"
        Action   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
        Resource = "*"
      },
    ]
  })
}

resource "aws_sfn_state_machine" "tuning" {
  name     = "${var.name_prefix}-fine-tuning"
  type     = "STANDARD"
  role_arn = aws_iam_role.sfn.arn

  definition = templatefile("${path.module}/statemachine.asl.json", {
    worker_function_arn = module.worker.function_arn
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.sfn.arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }

  tracing_configuration {
    enabled = var.enable_xray
  }

  tags = var.tags
}

# --- Scheduled reconcile + watchdog ------------------------------------------

resource "aws_cloudwatch_event_rule" "reconcile" {
  name                = "${var.name_prefix}-fine-tuning-reconcile"
  description         = "Cool expired warm families and advance active fine-tunes"
  schedule_expression = "rate(1 minute)"
  tags                = var.tags
}

resource "aws_cloudwatch_event_target" "reconcile" {
  rule      = aws_cloudwatch_event_rule.reconcile.name
  target_id = "fine-tuning-reconcile"
  arn       = module.worker.function_arn
  # 1-minute rule: cool expired warm families; Step Functions drives stage
  # progression, so no concurrent advance from this rule.
  input = jsonencode({ action = "reconcile", advance = false })
}

resource "aws_lambda_permission" "reconcile" {
  statement_id  = "AllowTuningReconcile"
  action        = "lambda:InvokeFunction"
  function_name = module.worker.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.reconcile.arn
}

resource "aws_cloudwatch_event_rule" "watchdog" {
  name                = "${var.name_prefix}-fine-tuning-watchdog"
  description         = "Watchdog for tunes stuck awaiting GPU capacity or lost reconciliation"
  schedule_expression = "rate(10 minutes)"
  tags                = var.tags
}

resource "aws_cloudwatch_event_target" "watchdog" {
  rule      = aws_cloudwatch_event_rule.watchdog.name
  target_id = "fine-tuning-watchdog"
  arn       = module.worker.function_arn
  # 10-minute safety net: also advance tunes whose Step Functions execution
  # stopped running unexpectedly.
  input = jsonencode({ action = "reconcile", advance = true })
}

resource "aws_lambda_permission" "watchdog" {
  statement_id  = "AllowTuningWatchdog"
  action        = "lambda:InvokeFunction"
  function_name = module.worker.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.watchdog.arn
}
