locals {
  backend_lambda_routes = {
    user_settings_get = {
      method               = "GET"
      path                 = "/v1/user/settings"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_settings_update = {
      method               = "POST"
      path                 = "/v1/user/settings"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_network_usage = {
      method               = "GET"
      path                 = "/v1/user/network"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    # Read-only rate-limit snapshot for the Usage page (backend in force + the
    # caller's per-policy window headroom). Never consumes a slot.
    user_ratelimit_usage = {
      method               = "GET"
      path                 = "/v1/user/ratelimit"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    # AI Assistant feedback. The browser cannot reach the agent service's own
    # `POST /feedback` (it would need the MicroVM ingress token), so a thumb is
    # recorded through the ordinary user API into the same AIFEEDBACK# item.
    avi_feedback = {
      method               = "POST"
      path                 = "/v1/ai-assistant/feedback"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    # DPDP data-principal routes (consent, access, erasure, grievance). The
    # ConsentGate mounted on every signed-in page reads GET /v1/user/consent, so
    # these must be registered or consent is never captured.
    user_consent_get = {
      method               = "GET"
      path                 = "/v1/user/consent"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_consent_record = {
      method               = "POST"
      path                 = "/v1/user/consent"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_consent_withdraw = {
      method               = "DELETE"
      path                 = "/v1/user/consent"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_data_export = {
      method               = "GET"
      path                 = "/v1/user/export"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_account_delete = {
      method               = "DELETE"
      path                 = "/v1/user/account"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_grievances_list = {
      method               = "GET"
      path                 = "/v1/user/grievances"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    user_grievance_create = {
      method               = "POST"
      path                 = "/v1/user/grievances"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_list = {
      method               = "GET"
      path                 = "/v1/knowledge-bases"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_create = {
      method               = "POST"
      path                 = "/v1/knowledge-bases"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_tags = {
      method               = "GET"
      path                 = "/v1/knowledge-bases/tags"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_events = {
      method               = "GET"
      path                 = "/v1/knowledge-bases/events"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_get = {
      method               = "GET"
      path                 = "/v1/knowledge-bases/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_delete = {
      method               = "DELETE"
      path                 = "/v1/knowledge-bases/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_presign = {
      method               = "POST"
      path                 = "/v1/knowledge-bases/{id}/documents/presign"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_inline = {
      method               = "POST"
      path                 = "/v1/knowledge-bases/{id}/documents/inline"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_complete = {
      method               = "POST"
      path                 = "/v1/knowledge-bases/{id}/documents/{docId}/complete"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_bases_document_delete = {
      method               = "DELETE"
      path                 = "/v1/knowledge-bases/{id}/documents/{docId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_list = {
      method               = "GET"
      path                 = "/v1/agent-skills"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_create = {
      method               = "POST"
      path                 = "/v1/agent-skills"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_mcp_servers = {
      method               = "GET"
      path                 = "/v1/agent-skills/mcp-servers"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_parse = {
      method               = "POST"
      path                 = "/v1/agent-skills/parse"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_catalog = {
      method               = "GET"
      path                 = "/v1/agent-skills/catalog"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_registry = {
      method               = "GET"
      path                 = "/v1/agent-skills/registry"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_import_preview = {
      method               = "POST"
      path                 = "/v1/agent-skills/import/preview"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_import = {
      method               = "POST"
      path                 = "/v1/agent-skills/import"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_resolve_repo = {
      method               = "POST"
      path                 = "/v1/agent-skills/resolve-repo"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_get = {
      method               = "GET"
      path                 = "/v1/agent-skills/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_update = {
      method               = "PUT"
      path                 = "/v1/agent-skills/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agent_skills_delete = {
      method               = "DELETE"
      path                 = "/v1/agent-skills/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_list = {
      method               = "GET"
      path                 = "/v1/agents"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_create = {
      method               = "POST"
      path                 = "/v1/agents"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_library = {
      method               = "GET"
      path                 = "/v1/agents/library"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_library_install = {
      method               = "POST"
      path                 = "/v1/agents/library/{id}/install"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_get = {
      method               = "GET"
      path                 = "/v1/agents/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_update = {
      method               = "PUT"
      path                 = "/v1/agents/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_delete = {
      method               = "DELETE"
      path                 = "/v1/agents/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_verify = {
      method               = "POST"
      path                 = "/v1/agents/{id}/verify"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_publish = {
      method               = "POST"
      path                 = "/v1/agents/{id}/publish"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_unpublish = {
      method               = "POST"
      path                 = "/v1/agents/{id}/unpublish"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_list = {
      method               = "GET"
      path                 = "/v1/workflows"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_create = {
      method               = "POST"
      path                 = "/v1/workflows"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_get = {
      method               = "GET"
      path                 = "/v1/workflows/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_update = {
      method               = "PUT"
      path                 = "/v1/workflows/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_delete = {
      method               = "DELETE"
      path                 = "/v1/workflows/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_verify = {
      method               = "POST"
      path                 = "/v1/workflows/{id}/verify"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    workflows_runs = {
      method               = "GET"
      path                 = "/v1/workflows/{id}/runs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_list = {
      method               = "GET"
      path                 = "/v1/custom-tools"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_create = {
      method               = "POST"
      path                 = "/v1/custom-tools"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_generate = {
      method               = "POST"
      path                 = "/v1/custom-tools/generate"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_test = {
      method               = "POST"
      path                 = "/v1/custom-tools/test"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_get = {
      method               = "GET"
      path                 = "/v1/custom-tools/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_update = {
      method               = "PUT"
      path                 = "/v1/custom-tools/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_delete = {
      method               = "DELETE"
      path                 = "/v1/custom-tools/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_tool_create = {
      method               = "POST"
      path                 = "/v1/custom-tools/{id}/tools"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_tool_get = {
      method               = "GET"
      path                 = "/v1/custom-tools/{id}/tools/{toolId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_tool_update = {
      method               = "PUT"
      path                 = "/v1/custom-tools/{id}/tools/{toolId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_tool_delete = {
      method               = "DELETE"
      path                 = "/v1/custom-tools/{id}/tools/{toolId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_sessions_list = {
      method               = "GET"
      path                 = "/v1/custom-tools/sessions"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_sessions_create = {
      method               = "POST"
      path                 = "/v1/custom-tools/sessions"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_session_get = {
      method               = "GET"
      path                 = "/v1/custom-tools/sessions/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_session_update = {
      method               = "PATCH"
      path                 = "/v1/custom-tools/sessions/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_session_delete = {
      method               = "DELETE"
      path                 = "/v1/custom-tools/sessions/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    custom_tools_session_turn = {
      method               = "POST"
      path                 = "/v1/custom-tools/sessions/{id}/turn"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    storage_files_list = {
      method               = "GET"
      path                 = "/v1/storage/files"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    storage_presign = {
      method               = "POST"
      path                 = "/v1/storage/presign"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    storage_complete = {
      method               = "POST"
      path                 = "/v1/storage/files/{fileId}/complete"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    storage_delete = {
      method               = "DELETE"
      path                 = "/v1/storage/files/{fileId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    support_messages_list = {
      method               = "GET"
      path                 = "/v1/support/messages"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    support_messages_create = {
      method               = "POST"
      path                 = "/v1/support/messages"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    support_message_get = {
      method               = "GET"
      path                 = "/v1/support/messages/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    support_message_reply = {
      method               = "POST"
      path                 = "/v1/support/messages/{id}/reply"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    notifications_list = {
      method               = "GET"
      path                 = "/v1/notifications"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    notifications_mark_all_read = {
      method               = "POST"
      path                 = "/v1/notifications/read-all"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    notification_mark_read = {
      method               = "POST"
      path                 = "/v1/notifications/{id}/read"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    notification_delete = {
      method               = "DELETE"
      path                 = "/v1/notifications/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    memory_list = {
      method               = "GET"
      path                 = "/v1/memory"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    memory_config = {
      method               = "PUT"
      path                 = "/v1/memory/config"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    memory_erase = {
      method               = "DELETE"
      path                 = "/v1/memory"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    memory_record_delete = {
      method               = "DELETE"
      path                 = "/v1/memory/records/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    # --- Fine-tuning (LoRA adapters) -------------------------------------------
    # Limits are resolved per request (platform default < per-user override), so
    # an admin change on /admin/tuning applies without a redeploy.
    fine_tuning_overview = {
      method               = "GET"
      path                 = "/v1/fine-tuning"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    fine_tuning_estimate = {
      method               = "POST"
      path                 = "/v1/fine-tuning/estimate"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      # Synthesis + estimate is cheap but not free; bound the burst.
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    fine_tuning_presign = {
      method               = "POST"
      path                 = "/v1/fine-tuning/datasets/presign"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
    fine_tuning_jobs_list = {
      method               = "GET"
      path                 = "/v1/fine-tuning/jobs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    fine_tuning_jobs_create = {
      method               = "POST"
      path                 = "/v1/fine-tuning/jobs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      # A run is a GPU job: this route is the expensive one.
      throttle_burst_limit = 5
      throttle_rate_limit  = 2
    }
    fine_tuning_job_get = {
      method               = "GET"
      path                 = "/v1/fine-tuning/jobs/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    fine_tuning_job_delete = {
      method               = "DELETE"
      path                 = "/v1/fine-tuning/jobs/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    fine_tuning_warm = {
      method               = "POST"
      path                 = "/v1/fine-tuning/warm"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      # Every warm-up starts a GPU: cheap to call, expensive to do.
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
    fine_tuning_compare = {
      method               = "POST"
      path                 = "/v1/fine-tuning/compare"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
    security_reports_list = {
      method               = "GET"
      path                 = "/v1/security/reports"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    security_reports_create = {
      method               = "POST"
      path                 = "/v1/security/reports"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_status = {
      method               = "GET"
      path                 = "/v1/guardrails"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_config = {
      method               = "PUT"
      path                 = "/v1/guardrails/config"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_test = {
      method               = "POST"
      path                 = "/v1/guardrails/test"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_create = {
      method               = "POST"
      path                 = "/v1/guardrails"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_get = {
      method               = "GET"
      path                 = "/v1/guardrails/{name}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_update = {
      method               = "PUT"
      path                 = "/v1/guardrails/{name}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    guardrails_delete = {
      method               = "DELETE"
      path                 = "/v1/guardrails/{name}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_providers = {
      method               = "GET"
      path                 = "/v1/vault/providers"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secrets_list = {
      method               = "GET"
      path                 = "/v1/vault/secrets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secrets_create = {
      method               = "POST"
      path                 = "/v1/vault/secrets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_test_adhoc = {
      method               = "POST"
      path                 = "/v1/vault/test"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_models = {
      method               = "POST"
      path                 = "/v1/vault/models"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secret_get = {
      method               = "GET"
      path                 = "/v1/vault/secrets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secret_update = {
      method               = "PUT"
      path                 = "/v1/vault/secrets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secret_delete = {
      method               = "DELETE"
      path                 = "/v1/vault/secrets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secret_test = {
      method               = "POST"
      path                 = "/v1/vault/secrets/{id}/test"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    vault_secret_reveal = {
      method               = "POST"
      path                 = "/v1/vault/secrets/{id}/reveal"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    agents_runs = {
      method               = "GET"
      path                 = "/v1/agents/{id}/runs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    conversations_list = {
      method               = "GET"
      path                 = "/v1/conversations"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    conversations_create = {
      method               = "POST"
      path                 = "/v1/conversations"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    conversations_get = {
      method               = "GET"
      path                 = "/v1/conversations/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    conversations_update = {
      method               = "PATCH"
      path                 = "/v1/conversations/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    conversations_delete = {
      method               = "DELETE"
      path                 = "/v1/conversations/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    # Public, unauthenticated: signed + expiring CloudWatch/X-Ray trace links.
    trace_link = {
      method               = "GET"
      path                 = "/v1/traces/{token}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "NONE"
    }
    run_feedback = {
      method               = "PUT"
      path                 = "/v1/feedback/{runId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_datasets = {
      method               = "GET"
      path                 = "/v1/evals/datasets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_dataset_create = {
      method               = "POST"
      path                 = "/v1/evals/datasets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_dataset_detail = {
      method               = "GET"
      path                 = "/v1/evals/datasets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_dataset_update = {
      method               = "PUT"
      path                 = "/v1/evals/datasets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_dataset_delete = {
      method               = "DELETE"
      path                 = "/v1/evals/datasets/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_cases = {
      method               = "GET"
      path                 = "/v1/evals/datasets/{id}/cases"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_case_create = {
      method               = "POST"
      path                 = "/v1/evals/datasets/{id}/cases"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_case_delete = {
      method               = "DELETE"
      path                 = "/v1/evals/datasets/{id}/cases/{caseId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_dataset_runs = {
      method               = "GET"
      path                 = "/v1/evals/datasets/{id}/runs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_runs = {
      method               = "GET"
      path                 = "/v1/evals/runs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_run_create = {
      method               = "POST"
      path                 = "/v1/evals/runs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_run_detail = {
      method               = "GET"
      path                 = "/v1/evals/runs/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_run_delete = {
      method               = "DELETE"
      path                 = "/v1/evals/runs/{id}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_run_cases = {
      method               = "GET"
      path                 = "/v1/evals/runs/{id}/cases"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    eval_run_case_detail = {
      method               = "GET"
      path                 = "/v1/evals/runs/{id}/cases/{caseId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_traces = {
      method               = "GET"
      path                 = "/v1/lab/traces"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_trace_to_dataset = {
      method               = "POST"
      path                 = "/v1/lab/traces/{traceId}/dataset"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_trace_to_queue = {
      method               = "POST"
      path                 = "/v1/lab/traces/{traceId}/queue"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_datasets = {
      method               = "GET"
      path                 = "/v1/lab/datasets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_dataset_create = {
      method               = "POST"
      path                 = "/v1/lab/datasets"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_queues = {
      method               = "GET"
      path                 = "/v1/lab/queues"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_queue_create = {
      method               = "POST"
      path                 = "/v1/lab/queues"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_score_configs = {
      method               = "GET"
      path                 = "/v1/lab/score-configs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_score_config_create = {
      method               = "POST"
      path                 = "/v1/lab/score-configs"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_metrics = {
      method               = "GET"
      path                 = "/v1/lab/metrics"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_playground_run = {
      method               = "POST"
      path                 = "/v1/lab/playground/run"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_playground_judge = {
      method               = "POST"
      path                 = "/v1/lab/playground/judge"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_trace_detail = {
      method               = "GET"
      path                 = "/v1/lab/traces/{traceId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_queue_items = {
      method               = "GET"
      path                 = "/v1/lab/queues/{queueId}/items"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    lab_queue_item_score = {
      method               = "POST"
      path                 = "/v1/lab/queues/{queueId}/items/{itemId}"
      lambda_invoke_arn    = module.user_api[0].invoke_arn
      lambda_function_name = module.user_api[0].function_name
      authorization_type   = "JWT"
    }
    knowledge_mcp = {
      method               = "POST"
      path                 = "/mcp"
      lambda_invoke_arn    = module.knowledge_mcp[0].invoke_arn
      lambda_function_name = module.knowledge_mcp[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 40
      throttle_rate_limit  = 20
    }
    code_interpreter_mcp = {
      method               = "POST"
      path                 = "/mcp/code-interpreter"
      lambda_invoke_arn    = module.code_interpreter[0].invoke_arn
      lambda_function_name = module.code_interpreter[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
    custom_tools_mcp = {
      method               = "POST"
      path                 = "/mcp/custom-tools"
      lambda_invoke_arn    = module.custom_tools[0].invoke_arn
      lambda_function_name = module.custom_tools[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    http_fetch_mcp = {
      method               = "POST"
      path                 = "/mcp/http-fetch"
      lambda_invoke_arn    = module.http_fetch[0].invoke_arn
      lambda_function_name = module.http_fetch[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    storage_mcp = {
      method               = "POST"
      path                 = "/mcp/storage"
      lambda_invoke_arn    = module.storage[0].invoke_arn
      lambda_function_name = module.storage[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    browser_mcp = {
      method               = "POST"
      path                 = "/mcp/browser"
      lambda_invoke_arn    = length(module.browser) > 0 ? module.browser[0].invoke_arn : ""
      lambda_function_name = length(module.browser) > 0 ? module.browser[0].function_name : ""
      authorization_type   = "JWT"
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
    admin_mcp_tools = {
      method               = "GET"
      path                 = "/v1/admin/mcp/tools"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_mcp_call = {
      method               = "POST"
      path                 = "/v1/admin/mcp/call"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_users_list = {
      method               = "GET"
      path                 = "/v1/admin/users"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_credits = {
      method               = "POST"
      path                 = "/v1/admin/users/{userId}/credits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_reset = {
      method               = "POST"
      path                 = "/v1/admin/users/{userId}/reset"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_unlimited = {
      method               = "POST"
      path                 = "/v1/admin/users/{userId}/unlimited"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    # Per-user resource caps (KBs/files/storage) — the admin console's lever for
    # an abusive account; the handler has existed but was not routable.
    admin_user_limits_get = {
      method               = "GET"
      path                 = "/v1/admin/users/{userId}/limits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_limits_set = {
      method               = "POST"
      path                 = "/v1/admin/users/{userId}/limits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    # Fine-tuning limits: platform defaults (all users) and per-user overrides.
    admin_tuning_limits_get = {
      method               = "GET"
      path                 = "/v1/admin/tuning/limits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_tuning_limits_set = {
      method               = "POST"
      path                 = "/v1/admin/tuning/limits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_tuning_limits_reset = {
      method               = "DELETE"
      path                 = "/v1/admin/tuning/limits"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_tuning_get = {
      method               = "GET"
      path                 = "/v1/admin/users/{userId}/tuning"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_user_tuning_set = {
      method               = "POST"
      path                 = "/v1/admin/users/{userId}/tuning"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_support_list = {
      method               = "GET"
      path                 = "/v1/admin/support"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_support_detail = {
      method               = "GET"
      path                 = "/v1/admin/support/{userId}/{ticketId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_support_reply = {
      method               = "POST"
      path                 = "/v1/admin/support/{userId}/{ticketId}/reply"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_support_status = {
      method               = "POST"
      path                 = "/v1/admin/support/{userId}/{ticketId}/status"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_security_list = {
      method               = "GET"
      path                 = "/v1/admin/security-reports"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_security_detail = {
      method               = "GET"
      path                 = "/v1/admin/security-reports/{userId}/{reportId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_security_status = {
      method               = "POST"
      path                 = "/v1/admin/security-reports/{userId}/{reportId}/status"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_identity = {
      method               = "GET"
      path                 = "/v1/admin/platform/identity"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_identity_token = {
      method               = "POST"
      path                 = "/v1/admin/platform/identity/token"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_registry = {
      method               = "GET"
      path                 = "/v1/admin/platform/registry"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_registry_publish = {
      method               = "POST"
      path                 = "/v1/admin/platform/registry/publish"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_registry_search = {
      method               = "GET"
      path                 = "/v1/admin/platform/registry/search"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_browser = {
      method               = "GET"
      path                 = "/v1/admin/platform/browser"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_browser_check = {
      method               = "POST"
      path                 = "/v1/admin/platform/browser/check"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_browser_session = {
      method               = "POST"
      path                 = "/v1/admin/platform/browser/session"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_browser_session_close = {
      method               = "POST"
      path                 = "/v1/admin/platform/browser/session/close"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_optimization = {
      method               = "GET"
      path                 = "/v1/admin/platform/optimization"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_bedrock_features = {
      method               = "GET"
      path                 = "/v1/admin/platform/bedrock-features"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_network_get = {
      method               = "GET"
      path                 = "/v1/admin/platform/network"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_platform_network_update = {
      method               = "POST"
      path                 = "/v1/admin/platform/network"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    # AI Assistant admin controls (/v1/admin/ai-assistant/*): the kill switch, the model pickers
    # and limits, plus the owner-scoped feedback/trace/conversation reads the
    # /admin/ai-assistant page makes. Distinct from `local.ai_assistant_routes`, which is the
    # user-facing /v1/ai-assistant/* ingress served by the AI Assistant control plane.
    admin_ai_assistant_config = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_config_update = {
      method               = "POST"
      path                 = "/v1/admin/ai-assistant"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_feedback = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/feedback"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_feedback_delete = {
      method               = "DELETE"
      path                 = "/v1/admin/ai-assistant/feedback/{userId}/{runId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_traces = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/traces"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_trace_detail = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/traces/{userId}/{traceId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_conversations = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/conversations"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_conversation_detail = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/conversations/{userId}/{conversationId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_evaluations = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/evaluations"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    # Start a RAGAS evaluation of the assistant's committed eval set. The console
    # creates the run and fires the eval worker (user-api) as a background invoke.
    admin_ai_assistant_evaluations_start = {
      method               = "POST"
      path                 = "/v1/admin/ai-assistant/evaluations"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_evaluation_detail = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/evaluations/{runId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_evaluation_case = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/evaluations/{runId}/cases/{caseId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_evaluation_delete = {
      method               = "DELETE"
      path                 = "/v1/admin/ai-assistant/evaluations/{runId}"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    admin_ai_assistant_knowledge = {
      method               = "GET"
      path                 = "/v1/admin/ai-assistant/knowledge"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    # Re-running ingestion for the platform corpus. Starts the same state machine the
    # S3 → EventBridge → SQS dispatcher starts, so an operator's button and a real
    # re-upload run identical code.
    admin_ai_assistant_reingest = {
      method               = "POST"
      path                 = "/v1/admin/ai-assistant/knowledge/reingest"
      lambda_invoke_arn    = module.admin_console[0].invoke_arn
      lambda_function_name = module.admin_console[0].function_name
      authorization_type   = "JWT"
    }
    mcp_catalog = {
      method               = "GET"
      path                 = "/v1/mcp/catalog"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_registry = {
      method               = "GET"
      path                 = "/v1/mcp/registry"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_list = {
      method               = "GET"
      path                 = "/v1/mcp/connections"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_create = {
      method               = "POST"
      path                 = "/v1/mcp/connections"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_get = {
      method               = "GET"
      path                 = "/v1/mcp/connections/{id}"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_delete = {
      method               = "DELETE"
      path                 = "/v1/mcp/connections/{id}"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_update = {
      method               = "PATCH"
      path                 = "/v1/mcp/connections/{id}"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_refresh = {
      method               = "POST"
      path                 = "/v1/mcp/connections/{id}/refresh"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_authorize = {
      method               = "POST"
      path                 = "/v1/mcp/connections/{id}/authorize"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_token = {
      method               = "POST"
      path                 = "/v1/mcp/connections/{id}/token"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_tools = {
      method               = "GET"
      path                 = "/v1/mcp/connections/{id}/tools"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_tool_update = {
      method               = "PATCH"
      path                 = "/v1/mcp/connections/{id}/tools"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_connections_call = {
      method               = "POST"
      path                 = "/v1/mcp/connections/{id}/call"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
    }
    mcp_oauth_callback = {
      method               = "GET"
      path                 = "/v1/mcp/oauth/callback"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "NONE"
    }
    remote_mcp = {
      method               = "POST"
      path                 = "/mcp/remote"
      lambda_invoke_arn    = module.mcp_connections[0].invoke_arn
      lambda_function_name = module.mcp_connections[0].function_name
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
  }

  agent_runtime_routes = var.enable_agent_runtime && var.agent_worker_image_uri != "" ? {
    # Auth is enforced at the gateway (JWT authorizer); the Lambda only launches a
    # Lambda MicroVM and returns its endpoint + ingress token. Gated on the worker
    # image URI because the control-plane Lambda only exists once the agent runtime
    # is deployed (see deploy-agent-runtime.sh).
    agent_run_session = {
      method               = "POST"
      path                 = "/v1/agent-run/session"
      lambda_invoke_arn    = one(module.agent_runtime[*].control_plane_invoke_arn)
      lambda_function_name = one(module.agent_runtime[*].control_plane_function_name)
      authorization_type   = "JWT"
      throttle_burst_limit = 10
      throttle_rate_limit  = 5
    }
  } : null

  # AI Assistant. Two routes, one function, deliberately different throttle ceilings:
  #
  #   * `/ask`   — signed in. The gateway validates the Auth0 JWT before the Lambda is
  #                invoked at all, so the function reads verified claims and never
  #                trusts a header or a body field.
  #   * `/guest` — unauthenticated by design (a guest has no account) and throttled
  #                much harder, because nothing upstream can tell one anonymous caller
  #                from another. The per-IP counter inside the function is the second
  #                layer behind this.
  #
  # Both are buffered: API Gateway cannot stream, and caps an integration at 30s,
  # which is why the Lambda timeout matches that ceiling exactly.
  ai_assistant_routes = var.enable_ai_assistant && one(module.ai_assistant[*].invoke_arn) != null ? {
    ai_assistant_ask = {
      method               = "POST"
      path                 = "/v1/ai-assistant/ask"
      lambda_invoke_arn    = one(module.ai_assistant[*].invoke_arn)
      lambda_function_name = one(module.ai_assistant[*].function_name)
      authorization_type   = "JWT"
      throttle_burst_limit = 20
      throttle_rate_limit  = 10
    }
    ai_assistant_guest = {
      method               = "POST"
      path                 = "/v1/ai-assistant/guest"
      lambda_invoke_arn    = one(module.ai_assistant[*].invoke_arn)
      lambda_function_name = one(module.ai_assistant[*].function_name)
      authorization_type   = "NONE"
      throttle_burst_limit = 4
      throttle_rate_limit  = 2
    }
  } : null
}

module "api_gateway" {
  count  = var.enable_api_gateway ? 1 : 0
  source = "../../modules/api_gateway"

  name_prefix          = "get1agent-prod"
  api_hostname         = var.api_hostname
  auth_domain          = var.auth_domain
  auth_audience        = var.auth_audience
  enable_custom_domain = var.enable_api_custom_domain

  cors_allow_origins = [
    "https://www.get1agent.com",
    "http://localhost:5173",
  ]

  # Common throttle for every route (per-route limits for the heavy MCP/agent
  # routes are set on the routes below).
  stage_throttle_burst_limit = var.stage_throttle_burst_limit
  stage_throttle_rate_limit  = var.stage_throttle_rate_limit

  # /health is a MOCK 200 integration inside the api_gateway module (no Lambda).
  # Route groups are composed in locals: `merge()` accepts several arguments and
  # ignores nulls, so each optional group (the agent runtime, AI Assistant) is its own flat
  # conditional instead of a ternary nested inside another ternary. Referencing a
  # module that `count = 0` removed is avoided with `one(...)`, which yields null
  # rather than erroring.
  lambda_routes = merge(
    local.backend_lambda_routes,
    local.agent_runtime_routes,
    local.ai_assistant_routes,
  )
}
