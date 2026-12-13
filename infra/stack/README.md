# infra/stack

The whole environment as one module. Every env root (`infra/envs/*`) calls this with different tfvars, which keeps dev and staging identical in shape (ADR-027).
