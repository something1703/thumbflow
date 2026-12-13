# Plan-only tests with a mocked provider: the gate, the experiment's blast radius and its safety valves.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    override_during = plan
    defaults        = { arn = "arn:aws:logs:ap-south-1:123456789012:log-group:/uc15/test/fis" }
  }
}

variables {
  name_prefix              = "uc15-test"
  account_id               = "123456789012"
  region                   = "ap-south-1"
  cluster_name             = "uc15-test"
  cluster_arn              = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"
  services                 = { live = "uc15-test-worker-live" }
  stop_condition_alarm_arn = "arn:aws:cloudwatch:ap-south-1:123456789012:alarm:uc15-test-live-oldest-age"
  log_group_prefix         = "/uc15/test"
}

run "disabled_creates_nothing" {
  command = plan

  assert {
    condition     = length(aws_fis_experiment_template.stop_half_workers) == 0 && length(aws_iam_role.fis) == 0 && length(aws_iam_role_policy.fis) == 0 && length(aws_cloudwatch_log_group.fis) == 0
    error_message = "enabled = false (the default) must create no chaos resources"
  }
  assert {
    condition     = output.experiment_template_id == null && output.role_arn == null && output.log_group_name == null && output.experiment_template_name == null
    error_message = "every output is null when disabled"
  }
}

run "disabled_needs_no_experiment_inputs" {
  command = plan
  variables {
    services                 = {}
    stop_condition_alarm_arn = ""
  }

  assert {
    condition     = length(aws_fis_experiment_template.stop_half_workers) == 0
    error_message = "a disabled module must accept empty services and alarm inputs"
  }
}

run "template_stops_half_of_the_live_workers" {
  command = plan
  variables {
    enabled = true
  }

  assert {
    condition     = length(aws_fis_experiment_template.stop_half_workers) == 1 && output.experiment_template_name == "uc15-test-stop-half-workers"
    error_message = "one template named <prefix>-stop-half-workers (architecture §16)"
  }
  assert {
    condition     = one(aws_fis_experiment_template.stop_half_workers[0].action).action_id == "aws:ecs:stop-task" && one(one(aws_fis_experiment_template.stop_half_workers[0].action).target).key == "Tasks" && one(one(aws_fis_experiment_template.stop_half_workers[0].action).target).value == "live-tasks"
    error_message = "action aws:ecs:stop-task aimed at the live target"
  }
  assert {
    condition     = one(aws_fis_experiment_template.stop_half_workers[0].target).resource_type == "aws:ecs:task" && one(aws_fis_experiment_template.stop_half_workers[0].target).selection_mode == "PERCENT(50)"
    error_message = "target is aws:ecs:task, PERCENT(50)"
  }
  assert {
    condition     = one(aws_fis_experiment_template.stop_half_workers[0].target).parameters == tomap({ cluster = "uc15-test", service = "uc15-test-worker-live" })
    error_message = "target is this cluster and the live service only"
  }
}

run "stop_condition_and_logging" {
  command = plan
  variables {
    enabled = true
  }

  assert {
    condition     = one(aws_fis_experiment_template.stop_half_workers[0].stop_condition).source == "aws:cloudwatch:alarm" && one(aws_fis_experiment_template.stop_half_workers[0].stop_condition).value == "arn:aws:cloudwatch:ap-south-1:123456789012:alarm:uc15-test-live-oldest-age"
    error_message = "the live-oldest-age alarm aborts the experiment"
  }
  assert {
    condition     = one(aws_fis_experiment_template.stop_half_workers[0].log_configuration).log_schema_version == 2 && one(one(aws_fis_experiment_template.stop_half_workers[0].log_configuration).cloudwatch_logs_configuration).log_group_arn == "arn:aws:logs:ap-south-1:123456789012:log-group:/uc15/test/fis:*"
    error_message = "experiment logs go to CloudWatch Logs"
  }
  assert {
    condition     = aws_cloudwatch_log_group.fis[0].name == "/uc15/test/fis" && aws_cloudwatch_log_group.fis[0].retention_in_days == 14
    error_message = "14-day log group under the project prefix"
  }
}

run "role_is_scoped_to_the_cluster" {
  command = plan
  variables {
    enabled = true
  }

  assert {
    condition     = one(data.aws_iam_policy_document.trust[0].statement).principals.*.identifiers[0] == toset(["fis.amazonaws.com"])
    error_message = "only FIS assumes the role"
  }
  assert {
    condition     = length([for c in one(data.aws_iam_policy_document.trust[0].statement).condition : c if c.variable == "aws:SourceAccount" && toset(c.values) == toset(["123456789012"])]) == 1 && length([for c in one(data.aws_iam_policy_document.trust[0].statement).condition : c if c.variable == "aws:SourceArn" && toset(c.values) == toset(["arn:aws:fis:ap-south-1:123456789012:experiment/*"])]) == 1
    error_message = "confused-deputy conditions on the trust policy"
  }
  assert {
    condition     = one([for s in data.aws_iam_policy_document.fis[0].statement : s.resources if s.sid == "StopWorkerTasks"]) == toset(["arn:aws:ecs:ap-south-1:123456789012:task/uc15-test/*"]) && one([for s in data.aws_iam_policy_document.fis[0].statement : s.actions if s.sid == "StopWorkerTasks"]) == toset(["ecs:StopTask", "ecs:DescribeTasks"])
    error_message = "StopTask and DescribeTasks only on tasks of this cluster"
  }
  assert {
    condition     = alltrue([for sid in ["StopWorkerTasks", "FindWorkerTasks"] : one([for s in data.aws_iam_policy_document.fis[0].statement : one([for c in s.condition : c.variable == "ecs:cluster" && c.test == "ArnEquals" && toset(c.values) == toset(["arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"])]) if s.sid == sid])])
    error_message = "every ECS statement is pinned to the cluster with ecs:cluster"
  }
  assert {
    condition     = !anytrue([for s in data.aws_iam_policy_document.fis[0].statement : anytrue([for a in s.actions : contains(["ecs:*", "*", "iam:PassRole", "sqs:*", "s3:*"], a) || startswith(a, "ecs:Update") || startswith(a, "ecs:Delete")])])
    error_message = "the role cannot do anything but stop tasks"
  }
}

run "backfill_lane_can_be_added" {
  command = plan
  variables {
    enabled      = true
    stop_percent = 25
    services     = { live = "uc15-test-worker-live", backfill = "uc15-test-worker-backfill" }
  }

  assert {
    condition     = length(aws_fis_experiment_template.stop_half_workers[0].action) == 2 && length(aws_fis_experiment_template.stop_half_workers[0].target) == 2 && alltrue([for t in aws_fis_experiment_template.stop_half_workers[0].target : t.selection_mode == "PERCENT(25)"])
    error_message = "one action and one target per service, all with the configured percentage"
  }
}

run "enabled_requires_services_and_alarm" {
  command = plan
  variables {
    enabled                  = true
    services                 = {}
    stop_condition_alarm_arn = ""
  }
  expect_failures = [var.services, var.stop_condition_alarm_arn]
}

run "stop_percent_validated" {
  command = plan
  variables {
    stop_percent = 0
  }
  expect_failures = [var.stop_percent]
}

run "log_retention_fixed" {
  command = plan
  variables {
    log_retention_days = 30
  }
  expect_failures = [var.log_retention_days]
}
