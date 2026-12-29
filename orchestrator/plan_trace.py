"""plan_trace (M1): one row per task with estimates, actuals, rules fired, verifier outcome and the control-arm flag.

This is EXPLAIN ANALYZE for the optimiser: the Statistics Store is rebuilt from
these rows nightly. The DDL is here so the schema and the record cannot drift
apart; writing uses psycopg when the stack is up.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

DDL = """
CREATE TABLE IF NOT EXISTS plan_trace (
  task_id            TEXT PRIMARY KEY,
  recorded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  task_type          TEXT NOT NULL,
  template_id        TEXT NOT NULL,
  data_class         TEXT NOT NULL,
  objective_primary  TEXT NOT NULL,
  difficulty_bucket  TEXT,
  plan_id            TEXT NOT NULL,
  chain              TEXT[] NOT NULL,
  arm_taken          TEXT NOT NULL,
  arm_table_choice   TEXT NOT NULL,
  control_arm        BOOLEAN NOT NULL DEFAULT FALSE,
  rules_fired        TEXT[] NOT NULL DEFAULT '{}',
  est_cost           DOUBLE PRECISION,
  act_cost           DOUBLE PRECISION,
  est_latency_s      DOUBLE PRECISION,
  act_latency_s      DOUBLE PRECISION,
  est_output_tokens  INTEGER,
  act_output_tokens  INTEGER,
  act_input_tokens   INTEGER,
  act_cache_tokens   INTEGER,
  gpu_seconds        DOUBLE PRECISION,
  verifier_outcome   TEXT,
  escalations        INTEGER NOT NULL DEFAULT 0,
  version_vector     JSONB NOT NULL DEFAULT '{}'::jsonb,
  trace_id           TEXT
);
CREATE INDEX IF NOT EXISTS plan_trace_type_time ON plan_trace (task_type, recorded_at);
"""


class PlanTrace(BaseModel):
    task_id: str
    task_type: str
    template_id: str
    data_class: str
    objective_primary: str
    plan_id: str
    chain: list[str]
    arm_taken: str
    arm_table_choice: str
    control_arm: bool = False
    difficulty_bucket: Optional[str] = None
    rules_fired: list[str] = Field(default_factory=list)
    est_cost: Optional[float] = None
    act_cost: Optional[float] = None
    est_latency_s: Optional[float] = None
    act_latency_s: Optional[float] = None
    est_output_tokens: Optional[int] = None
    act_output_tokens: Optional[int] = None
    act_input_tokens: Optional[int] = None
    act_cache_tokens: Optional[int] = None
    gpu_seconds: Optional[float] = None
    verifier_outcome: Optional[str] = None
    escalations: int = 0
    version_vector: dict = Field(default_factory=dict)
    trace_id: Optional[str] = None
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def ratio(self, name: str) -> Optional[float]:
        """actual / estimate for cost, latency or output tokens; None when either side is missing. Feeds the running-median correction."""
        est, act = getattr(self, f"est_{name}"), getattr(self, f"act_{name}")
        if est in (None, 0) or act is None:
            return None
        return act / est


INSERT_SQL = """
INSERT INTO plan_trace (task_id, recorded_at, task_type, template_id, data_class, objective_primary, difficulty_bucket, plan_id, chain,
  arm_taken, arm_table_choice, control_arm, rules_fired, est_cost, act_cost, est_latency_s, act_latency_s, est_output_tokens,
  act_output_tokens, act_input_tokens, act_cache_tokens, gpu_seconds, verifier_outcome, escalations, version_vector, trace_id)
VALUES (%(task_id)s, %(recorded_at)s, %(task_type)s, %(template_id)s, %(data_class)s, %(objective_primary)s, %(difficulty_bucket)s,
  %(plan_id)s, %(chain)s, %(arm_taken)s, %(arm_table_choice)s, %(control_arm)s, %(rules_fired)s, %(est_cost)s, %(act_cost)s,
  %(est_latency_s)s, %(act_latency_s)s, %(est_output_tokens)s, %(act_output_tokens)s, %(act_input_tokens)s, %(act_cache_tokens)s,
  %(gpu_seconds)s, %(verifier_outcome)s, %(escalations)s, %(version_vector)s::jsonb, %(trace_id)s)
ON CONFLICT (task_id) DO UPDATE SET act_cost = EXCLUDED.act_cost, act_latency_s = EXCLUDED.act_latency_s,
  act_output_tokens = EXCLUDED.act_output_tokens, act_input_tokens = EXCLUDED.act_input_tokens, act_cache_tokens = EXCLUDED.act_cache_tokens,
  gpu_seconds = EXCLUDED.gpu_seconds, verifier_outcome = EXCLUDED.verifier_outcome, escalations = EXCLUDED.escalations, trace_id = EXCLUDED.trace_id;
"""


def write(conn, record: PlanTrace) -> None:
    """Insert or update one row. `conn` is a psycopg connection (the M1 executor supplies it)."""
    import json

    params = record.model_dump()
    params["version_vector"] = json.dumps(params["version_vector"])
    with conn.cursor() as cur:
        cur.execute(DDL)
        cur.execute(INSERT_SQL, params)
    conn.commit()
