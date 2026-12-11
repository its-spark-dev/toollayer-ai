# ADR 0009 — Clean-room implementation

**Status:** Accepted · **Date:** 2026-08-05

The public implementation uses public specifications, independently authored contracts and
synthetic data. Prior work informed the choice of engineering problems. Each component was
implemented against its expected inputs, outputs and failure cases, with tests for those
behaviors. The [demo domain decision](0007-synthetic-demo-domain.md) explains the choice
of synthetic tools and roles.
