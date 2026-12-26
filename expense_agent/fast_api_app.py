# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import json
import logging
import os
from collections.abc import AsyncIterator

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner

from expense_agent.app_utils import services
from expense_agent.app_utils.a2a import attach_a2a_routes

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

allow_origins = (
    os.getenv("ALLOW_ORIGINS", "").split(",") if os.getenv("ALLOW_ORIGINS") else None
)
otel_to_cloud = False
# Cloud Run marks about one request every 10 s per instance as sampled
# (https://cloud.google.com/run/docs/trace), and a load balancer or caller can do
# the same on GKE. The default sampler follows that flag and drops every span of
# the other requests, so record a trace for each request.
os.environ.setdefault("OTEL_TRACES_SAMPLER", "always_on")

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRIGGER_OIDC_AUDIENCE = os.getenv("TRIGGER_OIDC_AUDIENCE") or None


def _normalize_subscription_name(subscription: str) -> str:
    """Reduce ``projects/p/subscriptions/name`` to ``name``."""
    normalized = subscription.strip().rstrip("/")
    if not normalized:
        return subscription
    return normalized.rsplit("/", 1)[-1] or normalized


async def _allow_local_trigger(request: Request) -> None:
    """Allow local trigger requests when OIDC authentication is not configured."""
    return None


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from expense_agent.agent import app as adk_app
    from expense_agent.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    app.state.runner = runner
    app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    yield


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=False,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    trigger_sources=["pubsub"],
    trigger_oidc_audience=TRIGGER_OIDC_AUDIENCE,
    trigger_auth_verifier=(
        None if TRIGGER_OIDC_AUDIENCE else _allow_local_trigger
    ),
    lifespan=lifespan,
)
app.title = "ambient-expense-agent"
app.description = "API for interacting with the Agent ambient-expense-agent"


@app.middleware("http")
async def normalize_pubsub_subscription(request: Request, call_next):
    """Normalize Pub/Sub subscription paths before the trigger handler runs.

    Pub/Sub push requests include the fully-qualified subscription resource
    (``projects/.../subscriptions/NAME``), which ADK uses as the session
    ``user_id``. Keeping only ``NAME`` makes session records readable.
    """
    if (
        request.method == "POST"
        and request.url.path.endswith("/trigger/pubsub")
    ):
        body = await request.body()
        if body:
            try:
                payload = json.loads(body)
            except (json.JSONDecodeError, UnicodeDecodeError):
                payload = None
            if isinstance(payload, dict):
                subscription = payload.get("subscription")
                if isinstance(subscription, str) and "/" in subscription:
                    short_name = _normalize_subscription_name(subscription)
                    logger.info(
                        "Normalizing Pub/Sub subscription %s to %s",
                        subscription,
                        short_name,
                    )
                    payload["subscription"] = short_name
                    request._body = json.dumps(payload).encode("utf-8")
    return await call_next(request)


# Main execution
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
    )
