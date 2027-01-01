variable "name_prefix" {
  type        = string
  description = "Resource name prefix, e.g. get1agent-prod"
}

variable "aws_region" {
  type        = string
  description = "AWS region where training jobs, datasets and DynamoDB live"
}

variable "serving_region" {
  type        = string
  default     = ""
  description = "Region for the serving endpoints and inference components (empty = aws_region); may differ when a region lacks GPU endpoint capacity"
}

variable "bucket_name" {
  type        = string
  description = "S3 bucket holding tuning datasets, checkpoints and adapters"
}

variable "bucket_arn" {
  type        = string
  description = "ARN of the tuning S3 bucket"
}

variable "dynamodb_table_name" {
  type        = string
  description = "DynamoDB table holding tune items, events and usage"
}

variable "dynamodb_table_arn" {
  type        = string
  description = "ARN of the DynamoDB table"
}

variable "worker_zip" {
  type        = string
  description = "Path to the fine-tuning pipeline Lambda zip"
}

variable "lambda_runtime" {
  type        = string
  default     = "python3.14"
  description = "Python runtime for the fine-tuning worker"
}

variable "bedrock_model_arns" {
  type        = list(string)
  default     = []
  description = "Bedrock model/inference-profile ARNs the worker may call (teacher/judge)"
}

variable "enable_xray" {
  type        = bool
  default     = true
  description = "Enable X-Ray tracing on the pipeline Lambda and state machine"
}

variable "log_retention_days" {
  type    = number
  default = 7
}

variable "training_image" {
  type        = string
  default     = "763104351884.dkr.ecr.ap-south-1.amazonaws.com/huggingface-pytorch-training:2.8.0-transformers4.56.2-gpu-py312-cu129-ubuntu22.04-v1.2"
  description = "Hugging Face PyTorch training image (the worker uploads train/ as a SageMaker submit dir)"
}

variable "inference_image" {
  type        = string
  default     = ""
  description = "SageMaker vLLM inference image used for the multi-LoRA family endpoints (empty = resolve the vLLM DLC image in serving_region)"
}

variable "serving_instance_type" {
  type        = string
  default     = "ml.g6.xlarge"
  description = "Primary instance type for the per-family SageMaker endpoints"
}

variable "serving_fallback_instance_types" {
  type        = list(string)
  default     = ["ml.g5.2xlarge", "ml.g5.xlarge", "ml.g5.4xlarge", "ml.g6e.xlarge"]
  description = "Fallback instance types (priority order) for SageMaker heterogeneous instance pools when the primary type has insufficient capacity"
}

variable "endpoint_families" {
  type = map(object({
    model_id      = string
    tool_parser   = string
    max_model_len = optional(number, 8192)
    chat_template = optional(string, "")
    instance_type = optional(string, "")
  }))
  default = {
    qwen = {
      model_id    = "Qwen/Qwen3-4B-Instruct-2507"
      tool_parser = "hermes"
    }
    llama = {
      model_id    = "meta-llama/Llama-3.2-3B-Instruct"
      tool_parser = "llama3_json"
    }
    phi = {
      model_id    = "microsoft/Phi-4-mini-instruct"
      tool_parser = "hermes"
    }
    mistral = {
      model_id    = "mistralai/Ministral-3-8B-Instruct-2512"
      tool_parser = "mistral"
    }
  }
  description = "Per-family base model + vLLM settings for the serving endpoints"
}

variable "enable_serving_endpoints" {
  type        = bool
  default     = true
  description = "Create the per-family SageMaker endpoints and base inference components (0 copies at rest)"
}

variable "teacher_model" {
  type        = string
  default     = "global.amazon.nova-2-lite-v1:0"
  description = "Bedrock model that synthesises instruction pairs during Prepare"
}

variable "judge_model" {
  type        = string
  default     = "global.amazon.nova-2-lite-v1:0"
  description = "Bedrock model that judges synthesised pairs during Prepare"
}

variable "max_chunks" {
  type        = number
  default     = 60
  description = "Upper bound on chunks synthesised during Prepare"
}

variable "stage_min_seconds" {
  type        = number
  default     = 45
  description = "Minimum seconds between reconcile advances for the same tune"
}

variable "max_runtime_minutes" {
  type        = number
  default     = 60
  description = "Hard ceiling on a SageMaker training job in minutes"
}

variable "huggingface_token" {
  type        = string
  default     = ""
  sensitive   = true
  description = "Optional Hugging Face token for gated base models (Llama); passed as HF_TOKEN"
}

variable "tags" {
  type    = map(string)
  default = {}
}
