# 09 — Viva question bank (SAA-C03 aligned)

Rubric criterion 9 says viva questions are aligned to the AWS Solutions Architect – Associate (SAA-C03) exam. Its four domains are: secure architectures, resilient architectures, high-performing architectures, cost-optimised architectures. Below are the questions an examiner is likely to ask **about this project**, grouped by domain, with model answers in our own design's terms. Placeholders like *(E2)* mean "quote the measured number from that experiment".

How to use: read the answer, then explain it out loud without looking. Each answer should take 30–60 seconds. If an answer needs a diagram, point at the architecture diagram.

---

## A. Design secure architectures

**A1. How does the worker get AWS credentials? There are no keys in your code.**
Through the ECS **task role**. Fargate exposes temporary STS credentials to the container through the container credentials endpoint; the AWS SDK picks them up automatically and they rotate on their own. Nothing is stored in the image, the repository or environment variables.

**A2. What is the difference between the task role and the task execution role?**
The execution role is used by the ECS agent *to start* the task: pull the image from ECR, write logs, fetch Parameter Store values. The task role is used by *our code* while running: read SQS, read originals, write thumbnails, update DynamoDB. Keeping them separate means the application never gets image-pull or secret-fetch permissions it doesn't need.

**A3. How does GitHub Actions deploy without stored AWS keys?**
OpenID Connect. GitHub issues a signed token for each job; AWS STS exchanges it via `AssumeRoleWithWebIdentity` for short-lived credentials of a role whose trust policy checks the audience (`sts.amazonaws.com`) and the subject (repo + branch, PR or environment). We have three roles — plan, deploy, apply — each limited to its job.

**A4. What is the confused-deputy problem and how did you prevent it on the queue?**
A service acting on behalf of someone else (here S3) could be tricked into using its permissions for another account's resource. Our queue policy allows `s3.amazonaws.com` to send messages only when `aws:SourceArn` is our originals bucket and `aws:SourceAccount` is our account.

**A5. SSE-S3 vs SSE-KMS vs SSE-C — what did you use and why?**
SSE-KMS with our customer-managed key for originals (personal data: we control the key policy, see key use in CloudTrail, rotation is on) and S3 Bucket Keys to cut KMS request costs. SSE-S3 for thumbnails, which are public by design and served through CloudFront. SSE-C (customer-provided keys per request) doesn't fit: we'd have to manage keys in the client.

**A6. Why didn't you encrypt the SQS queue with the `aws/sqs` key?**
S3 must be able to use the key to publish encrypted messages, and the key policy of an AWS-managed key cannot be changed to allow that. Options are a customer-managed key with a key policy granting S3 (and EventBridge), or SSE-SQS. We chose SSE-SQS: encrypted at rest, no key policy to maintain.

**A7. Parameter Store vs Secrets Manager — which and why?**
Parameter Store for configuration (free for standard parameters, hierarchical paths, `SecureString` with KMS). Secrets Manager is built for credentials that need automatic rotation (e.g. database passwords) and costs per secret per month. Our system has no credentials at all — everything uses IAM roles — so the only sensitive value, the alert email, is a `SecureString`.

**A8. How do you stop someone uploading a 2 GB file or an SVG?**
The upload API only signs presigned POST policies with a `content-length-range` up to 15 MiB, an exact key, and an exact allowed `Content-Type`; S3 itself rejects anything else before we pay to process it. The worker then checks magic bytes (JPEG/PNG/WebP only) and libvips runs with untrusted loaders (SVG, PDF, etc.) blocked.

**A9. What is a decompression bomb and how do you handle it?**
A small file that decodes into an enormous image (e.g. a 400-megapixel PNG of one colour), designed to exhaust memory. We read only the header first and reject anything above 50 megapixels before decoding pixels; the image is recorded as `REJECTED/TOO_MANY_PIXELS`. *(E5 shows it.)*

**A10. How does the malware gate work, and why does the bucket policy exempt GuardDuty?**
GuardDuty Malware Protection scans each new object and tags it with the result; the scan-result event, not the raw upload event, goes to our queue. A bucket policy denies reads of any object not tagged `NO_THREATS_FOUND` — even to admins — so nothing unscanned can be processed. GuardDuty's own role must be exempt or it could not read objects to scan them.

**A11. Security groups vs network ACLs?**
Security groups are stateful and attached to ENIs (return traffic is automatically allowed); NACLs are stateless and attached to subnets (rules needed both ways, evaluated in order). Our worker SG has **no inbound rules** and only 443 outbound; the endpoint SG accepts 443 only from the worker SG. We left NACLs at default because SGs already express the intent precisely.

**A12. How do tasks in private subnets reach S3, ECR and SQS without a NAT gateway?**
VPC endpoints. **Gateway** endpoints (S3, DynamoDB) are route-table entries and free. **Interface** endpoints (ECR API/DKR, Logs, SQS, SSM, ECS) are ENIs with private DNS in our subnets, billed per hour per AZ. ECR image layers come from S3, so the S3 gateway endpoint is needed for image pulls too.

**A13. How do you enforce encryption in transit?**
Bucket policies deny any request with `aws:SecureTransport = false`; CloudFront redirects HTTP to HTTPS with TLS 1.2 minimum; API Gateway is HTTPS/WSS only; SDKs use HTTPS endpoints.

**A14. How did you check your IAM policies are least privilege?**
Every policy names specific actions and resource ARNs; KMS use is restricted with `kms:ViaService`. We validated policies with IAM Access Analyzer policy validation and checkov in CI, and reviewed each role against `01-architecture.md` §9.

## B. Design resilient architectures

**B1. A worker crashes halfway through an image. What happens?**
It never deleted the message, so after the visibility timeout (120 s) SQS makes it visible again and another worker takes it. The ledger lease has expired by then, so the new worker can claim it; outputs go to deterministic keys, so a partial earlier write is simply overwritten.

**B2. How did you choose the visibility timeout, and what if it is too short?**
Several times the worst processing time we measured *(E1, E4)*, and a heartbeat extends it for long jobs. Too short means a message reappears while still being processed, so two workers process it — our ledger turns the second into a `Duplicate`, but it wastes compute.

**B3. What is the DLQ for, and why is its retention longer than the source queue's?**
After 3 failed receives a message moves to the DLQ so one poison message can't block or loop forever; an alarm notifies us and we redrive after a fix. On standard queues a message keeps its original enqueue timestamp when moved, so if the DLQ's retention were the same as the source's, it could expire almost immediately.

**B4. Standard or FIFO queue — and why not FIFO?**
Standard. S3 event notifications can't target FIFO queues, we don't need ordering, and standard queues have far higher throughput. Duplicates (at-least-once delivery) are handled by idempotent processing.

**B5. How do you get "exactly once" results from an at-least-once system?**
Idempotency: a conditional DynamoDB claim with a lease (only one worker can own an image), a conditional completion, and deterministic output keys. Duplicate deliveries become `Outcome=Duplicate` and do no work. *(E5 replay, E6 counts.)*

**B6. What happens if an Availability Zone fails?**
Workers run in two AZs; the service keeps running in the other one and autoscaling replaces lost capacity there. S3, SQS, DynamoDB, Lambda and API Gateway are regional, multi-AZ services. There is no single-AZ component in the data path (no NAT gateway, no single instance).

**B7. Scale-in could kill a task that's processing. How do you prevent losing work?**
Three layers: scale-in triggers only when *visible + in-flight* messages are zero for 3 minutes; busy tasks set ECS task scale-in protection; and on SIGTERM the worker stops receiving, finishes in-flight images within the stop timeout, and releases unstarted messages immediately.

**B8. How do you handle Fargate Spot interruptions?**
Spot gives a two-minute warning delivered as SIGTERM — the same graceful drain path as scale-in. Anything not finished returns to the queue. The live lane also has an On-Demand weight so work continues if Spot capacity is short.

**B9. How does your system heal itself?**
Container health checks (heartbeat file) let ECS replace hung tasks; the service scheduler keeps the desired count; the deployment circuit breaker and alarm-based rollback undo bad releases; an EventBridge rule notifies us when a task is replaced unexpectedly. *(Live demo: stop two tasks.)*

**B10. Circuit breaker vs alarm rollback — why both?**
The circuit breaker catches tasks that fail to start or fail health checks. A release that starts fine but fails every job would pass it; the alarm on the worker error rate catches that and triggers rollback. *(E7: rollback time.)*

**B11. Why put a queue between S3 and the workers instead of calling processing directly?**
Decoupling: uploads never wait for processing, bursts are absorbed by the queue instead of overloading workers, failures are retried automatically, and the queue length becomes the scaling signal.

**B12. What are your RPO and RTO?**
For worker/AZ failures and bad deploys, RPO is zero (no committed work lost) and RTO is minutes. Originals have 7 days of version history; the ledger has PITR. Region loss is out of scope by design; production would add cross-region replication and a second stack. Details in `07-well-architected.md`.

## C. Design high-performing architectures

**C1. Why scale on `ApproximateNumberOfMessagesVisible`, and what is wrong with it?**
The brief requires it, and it directly measures waiting work. Its flaw is that it ignores current capacity: 500 messages means something very different for 1 task than for 20, so under steady load a step policy keeps adding tasks. AWS recommends **backlog per task** (visible ÷ running tasks) with target tracking; we implemented both and compared them. *(E3 numbers.)*

**C2. Why can't target tracking scale from zero?**
It computes the new capacity in proportion to current capacity, and at zero there is nothing to scale from (backlog ÷ 0 tasks is also undefined). We keep a simple step policy that sets capacity to 1 when messages appear.

**C3. Step scaling vs target tracking vs scheduled scaling?**
Step scaling reacts to alarm breaches with steps you define (good for a raw metric like queue depth). Target tracking keeps a metric at a target automatically (good when the metric falls proportionally with capacity, like backlog per task or CPU). Scheduled scaling changes capacity at known times — not useful for unpredictable uploads.

**C4. Why does scaling take a minute or two to react?**
SQS publishes CloudWatch metrics at one-minute granularity, the alarm needs a datapoint, then Fargate needs time to start a task and pull the image. Our timeline shows the real queue (sampled every 2 s) next to what the autoscaler sees. *(E2: burst → first task.)*

**C5. Long polling vs short polling?**
Long polling waits up to 20 seconds for messages and queries all SQS servers, which removes empty responses and lowers cost and latency at low load. We use 20 s.

**C6. Why libvips, and why one libvips thread per image?**
libvips streams the image and uses shrink-on-load, so it's faster and uses much less memory than decoding whole images. On a half-vCPU task, parallelising across images with one thread each avoids CPU oversubscription. *(E4.)*

**C7. Why CloudFront? OAC or OAI?**
Thumbnails are read many times; CloudFront caches them at the edge (immutable keys → cache forever), reduces S3 GETs and lowers latency. We use Origin Access Control, the recommended successor to OAI (supports SSE-KMS, all regions and more request types); the buckets stay private.

**C8. Why DynamoDB and not RDS for metadata?**
Access is by key (`image_id`) at bursty write rates; DynamoDB on-demand scales instantly, needs no instance, and charges per request. We avoided a GSI on `status` because a burst would make it a hot partition; we query by `run_id` instead.

**C9. HTTP API or REST API in API Gateway?**
HTTP API: cheaper and lower latency, enough for our two routes. REST API adds features we don't need (usage plans/API keys, request validation, direct WAF association).

## D. Design cost-optimised architectures

**D1. What does this system cost when nobody is using it?**
Close to nothing: zero tasks, no NAT gateway, no load balancer, on-demand DynamoDB, pay-per-request APIs; the KMS key and storage are the main fixed costs. With private networking on, the interface endpoints add an hourly cost, which is why we enable it only for demo week and staging. *(08-cost.md.)*

**D2. NAT gateway vs VPC endpoints?**
A NAT gateway charges per hour plus per GB processed and gives general internet egress we don't need. Gateway endpoints for S3/DynamoDB are free; interface endpoints charge per hour per AZ but keep traffic private. For a scale-to-zero workload, endpoints only while needed are the cheaper, more secure choice.

**D3. Fargate vs Lambda vs EC2 for the workers?**
EC2 is cheapest at steady high utilisation but we would manage instances and pay when idle. Lambda is simplest for spiky work but has per-invocation pricing, a 15-minute limit and native-library cold starts. Fargate gives containers without servers and scales to zero; with Spot and Graviton it's cheap for bursty CPU work. *(Optional E10 compares Lambda.)*

**D4. What do Spot and Graviton save you, and what is the risk?**
Graviton has a lower price per vCPU-hour; Fargate Spot is discounted heavily versus On-Demand. The risk is interruption, which our idempotent, gracefully draining workers tolerate. *(08-cost.md: cost per 1,000 thumbnails, ARM Spot mix vs x86 On-Demand.)*

**D5. How do you track and control spend?**
Default tags on every resource, `Project`/`Env` activated as cost allocation tags, an AWS Budgets alert, a Pricing Calculator estimate, cost per 1,000 thumbnails from every run, and verified teardown.

**D6. Which S3 storage choices did you make?**
Standard for active data; originals move to Intelligent-Tiering after 30 days; noncurrent versions expire after 7 days; incomplete multipart uploads are aborted after 1 day; thumbnails are small and hot, so Standard + CloudFront.

## E. DevOps, IaC and delivery (course-specific)

**E1. Where is your Terraform state and how is it locked?**
In a versioned, encrypted, private S3 bucket created by a separate bootstrap stack; Terraform ≥ 1.10 uses S3-native locking (`use_lockfile`), so no DynamoDB lock table is needed. Each environment has its own state key.

**E2. How do you stop Terraform, CI and autoscaling fighting each other?**
The ECS services ignore changes to `task_definition` and `desired_count`: Terraform owns infrastructure and configuration, CI owns which image runs, autoscaling owns how many tasks. Worker configuration lives in Parameter Store, so it changes without a new image.

**E3. How do dev and staging differ, and why not Terraform workspaces?**
Same modules, different `tfvars` (CIDR, limits, flags) and separate state keys; CI plans both on every PR. Separate root directories are explicit in code review and harder to apply to the wrong environment than workspaces.

**E4. Which deployment strategies do you use and why?**
Rolling for workers — a queue consumer receives no traffic to shift, so blue/green would just run both versions on the same queue at extra cost. Canary for the upload API — Lambda alias + CodeDeploy shifts 10 % of requests for 5 minutes and rolls back automatically on alarms. *(E7, E7b.)*

**E5. How are artifacts versioned?**
Container images are tagged with the git SHA in ECR with immutable tags; Lambda code is published as numbered versions behind the `live` alias; `build.json` records commit → image digest → task definition revision for every deploy.

**E6. What do your CI gates check?**
Lint, format, strict typing and tests (with coverage) for Python; Trivy image scanning; tflint, checkov and `terraform test` for IaC; gitleaks for secrets; a Terraform plan posted on every PR; a smoke test after every deploy.

**E7. How do you know no images were lost?**
Reconciliation: for each run we compare what the client uploaded with the ledger (done + rejected + in DLQ + failed) and check every output object exists. Across all experiments, lost = 0. *(Quote total images processed.)*

**E8. What is your branching strategy?**
Trunk-based: `main` always deployable, short-lived branches per task, pull requests with required checks, conventional commits, a tag at each phase gate.

---

## Individual contribution (fill in if you work as a team)

| Member | Owned | Can explain in depth |
|---|---|---|
| *(name)* | *(e.g. Terraform modules, CI/CD)* | *(e.g. A3, E1–E5)* |
| *(name)* | *(e.g. worker, experiments)* | *(e.g. B1–B10, C1–C6)* |
| *(name)* | *(e.g. UI, realtime, docs)* | *(e.g. C7, D1–D6)* |

Each member should be able to answer every question in their column and at least five from each other domain.
