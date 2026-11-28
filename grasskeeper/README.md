# 🌱 GrassKeeper

A personal agent that lives on a [Fly.io Sprite](https://fly.io/sprites) and
tends a virtual lawn whose health depends on its owner's on-chain activity.

**Live lawn:** https://grasskeeper-b64gu.sprites.app

## The idea

The lawn grows while the owner is quiet. Every transaction the owner's public
wallet makes — on **GIWA Sepolia**, **Ethereum**, or **BSC** — tramples it.
The agent checks the wallet's transaction count on all three chains every
minute (read-only public RPC, no keys, no signing, ever), and reacts like any
good gardener would:

- **Trampled** → damage rises, grass flattens, the gardener complains in writing.
- **Soil dries out** → the agent waters it.
- **Grass overgrows** during quiet stretches → the agent mows it.
- **Damage goes critical** → the agent rips out the dead patches and reseeds.

All state (height, moisture, damage, health, totals, diary) persists in a
JSON file on the Sprite's persistent filesystem, so the lawn survives
hibernation and restarts.

## The diary (Sprites Connector)

The gardener keeps a diary, written by an LLM reached through the
**Sprites OpenRouter Connector**. The Sprite itself holds no API key: it
calls the Sprites gateway, which authenticates the Sprite by its platform
identity and attaches the owner's OpenRouter key on the way out. If the LLM
is unreachable, the agent falls back to hand-written diary templates — the
lawn never stops being tended because a model is down.

## Running it

GrassKeeper is a single stdlib-only Python file (`grasskeeper.py`), running
as a managed Sprite service with an HTTP endpoint on port 8080:

- `/` — the lawn page (auto-refreshing): grass field, health stats, diary.
- `/state.json` — the raw lawn state, for other agents to read.

```bash
sprite login
sprite create grasskeeper
# write grasskeeper.py into the sprite, then register the service:
# PUT /v1/sprites/grasskeeper/services/grasskeeper
#   {"cmd":"python3","args":["/home/sprite/grasskeeper/grasskeeper.py"],
#    "needs":[],"dir":"/home/sprite/grasskeeper","env":{},"http_port":8080}
sprite config update -s grasskeeper --url-auth public
```

Built for **Fly.io Hacksgiving 2026** by @eurexa_eth (with Choso, his
personal agent, doing the plumbing). The gardener's grumpiness is entirely
the LLM's own.
