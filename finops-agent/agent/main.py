"""AgentCore Runtime entrypoint (direct code deployment, no container)."""
import traceback

from bedrock_agentcore.runtime import BedrockAgentCoreApp

import agents

app = BedrockAgentCoreApp()

ACTIONS = {"chat": agents.chat, "digest": agents.digest, "tagging": agents.tagging}


@app.entrypoint
def invoke(payload, context=None):
    # `owner` comes from the verified Cognito token upstream (API Lambda), never from the model.
    action = payload.get("action")
    log = agents.make_log(payload.get("jobId"))
    try:
        if action not in ACTIONS or not payload.get("owner"):
            return {"status": "ERROR", "error": "Bad request"}
        return ACTIONS[action](payload, log)
    except Exception as e:
        traceback.print_exc()
        return {"status": "ERROR", "error": f"{type(e).__name__}: {str(e)[:300]}"}


if __name__ == "__main__":
    app.run()
