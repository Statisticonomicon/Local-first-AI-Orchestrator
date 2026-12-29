"""Prefect spike (M0, Open Decision 1): approval pause with typed input, global concurrency limits, resume after restart.

Usage (PREFECT_API_URL must point at the server):
  python spikes/prefect_spike.py concurrency        # two runs under limit 'spike-gpu' (1 slot): the second must wait
  python spikes/prefect_spike.py serve              # serve the approval flow as a deployment (blocks; run in background)
  python spikes/prefect_spike.py trigger            # start one approval run; prints the flow run id
  python spikes/prefect_spike.py status RUN_ID      # print the run's state name
  python spikes/prefect_spike.py resume RUN_ID      # resume with typed input {approved: true}
Findings are recorded in HANDOVER.md; this file stays as the reproducible check.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime

from prefect import flow, get_run_logger
from prefect.concurrency.sync import concurrency
from prefect.deployments import run_deployment
from prefect.flow_runs import suspend_flow_run
from prefect.input import RunInput


class Approval(RunInput):
    approved: bool
    note: str = ""


@flow(name="spike-concurrency", log_prints=True)
def concurrency_flow(label: str, seconds: int = 6) -> str:
    with concurrency("spike-gpu", occupy=1):
        start = datetime.now().isoformat(timespec="seconds")
        time.sleep(seconds)
        end = datetime.now().isoformat(timespec="seconds")
    return f"{label}: held slot {start} -> {end}"


@flow(name="spike-approval", log_prints=True)
def approval_flow(item: str = "demo") -> str:
    logger = get_run_logger()
    logger.info("about to suspend for approval of %s", item)
    decision = suspend_flow_run(wait_for_input=Approval, timeout=3600)
    logger.info("resumed: approved=%s note=%r", decision.approved, decision.note)
    return "approved" if decision.approved else "rejected"


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "concurrency":
        import concurrent.futures as cf
        with cf.ThreadPoolExecutor(2) as ex:
            futs = [ex.submit(concurrency_flow, "A"), ex.submit(concurrency_flow, "B")]
            for f in futs:
                print(f.result())
        return 0
    if cmd == "serve":
        approval_flow.serve(name="spike-approval-deployment", tags=["spike"])
        return 0
    if cmd == "trigger":
        fr = run_deployment(name="spike-approval/spike-approval-deployment", parameters={"item": "page-42"}, timeout=0)
        print(fr.id)
        return 0
    if cmd == "status" and len(argv) == 3:
        from prefect.client.orchestration import get_client
        import asyncio

        async def _s():
            async with get_client() as c:
                fr = await c.read_flow_run(argv[2])
                return fr.state.name if fr.state else "unknown"

        print(asyncio.run(_s()))
        return 0
    if cmd == "resume" and len(argv) == 3:
        from prefect.flow_runs import resume_flow_run
        resume_flow_run(argv[2], run_input={"approved": True, "note": "spike ok"})
        print("resume requested")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
