output "function_name" {
  value       = module.worker.function_name
  description = "Fine-tuning pipeline worker Lambda name"
}

output "function_arn" {
  value       = module.worker.function_arn
  description = "Fine-tuning pipeline worker Lambda ARN"
}

output "role_name" {
  value       = module.worker.role_name
  description = "Fine-tuning pipeline worker IAM role name"
}

output "state_machine_arn" {
  value       = aws_sfn_state_machine.tuning.arn
  description = "Fine-tuning Step Functions state machine ARN"
}

output "state_machine_name" {
  value       = aws_sfn_state_machine.tuning.name
  description = "Fine-tuning Step Functions state machine name"
}

output "runtime_env" {
  value       = local.runtime_env
  description = "TUNING_* environment variables the agent runtime needs for tuned adapters"
}

output "endpoint_names" {
  value       = local.endpoint_names
  description = "Per-family SageMaker endpoint names"
}

output "base_component_names" {
  value       = local.base_component_names
  description = "Per-family base inference component names"
}

output "sagemaker_endpoint_arns" {
  value       = values(local.endpoint_arns)
  description = "SageMaker endpoint ARNs for tuned inference (agent runtime IAM)"
}

output "sagemaker_inference_component_arns" {
  value = concat(
    values(local.base_component_arns),
    [local.adapter_component_arn_pattern],
  )
  description = "SageMaker inference component ARNs the agent runtime may warm/describe"
}

output "training_role_arn" {
  value       = aws_iam_role.training.arn
  description = "SageMaker training execution role ARN"
}

output "serving_role_arn" {
  value       = aws_iam_role.serving.arn
  description = "SageMaker serving execution role ARN"
}
