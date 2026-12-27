# Models

Teammates think with a language model. OpenTeammate brings none and prefers none: it asks each
server which models it has, and you choose. Each teammate can use a different one.

## Ollama

`./install.sh` runs [Ollama](https://ollama.com) next to the app, so nothing else is needed.

1. Open **Settings**, **Models**.
2. Under **Download a model**, enter a name from the [Ollama library](https://ollama.com/library) or
   take a suggestion, and press **Download**.
3. Press **Test this model**. The test asks for an answer and for a tool call, because a teammate that cannot
   use tools can only talk.

The same on the command line:

```bash
docker compose exec ollama ollama pull qwen3:8b
```

Without the Docker setup, install Ollama from its website and run `ollama pull qwen3:8b`.
OpenTeammate looks for it at `http://localhost:11434`.

### Which size

What matters is memory: the graphics card's, or the computer's when there is none. As a rough guide
for models in the usual 4-bit form:

| Memory for the model | Size | What to expect |
| --- | --- | --- |
| 4 GB | 3 to 4 billion parameters | Chat, short summaries, one tool at a time |
| 8 GB | 7 to 9 billion | Everyday tasks with a few steps |
| 16 to 24 GB | 14 to 32 billion | Longer tasks, code changes, delegation |
| 48 GB and more | 70 billion and more | The best that runs at home |

Choose a model that its page marks with **tools**. Others work too, through a text format that
OpenTeammate explains to them, but they make more mistakes.

### A graphics card in Docker

On Linux, install the NVIDIA Container Toolkit and start with the extra file:

```bash
docker compose -f compose.yaml -f deploy/compose.gpu.yaml up -d
```

To keep it that way, add `COMPOSE_FILE=compose.yaml:deploy/compose.gpu.yaml` to `.env`. Docker on a
Mac cannot use the graphics chip, so install Ollama directly there and run
`./install.sh --no-ollama`.

### An Ollama that you already run

```bash
./install.sh --no-ollama
```

The app then looks at `http://host.docker.internal:11434`. On Linux, Ollama has to listen beyond
the local address for that. Set `OLLAMA_HOST=172.17.0.1` for its service, which is the address of
your computer on Docker's own network. Ollama has no sign-in, so never open it to a real network.

## llama.cpp, vLLM, LM Studio and others

Anything with an OpenAI-compatible interface works. Start it, open **Settings**, **Models**, and
press **Look for models** to find servers on this machine, or **Add a model server** to enter an
address.

| Server | Usual address |
| --- | --- |
| llama.cpp (`llama-server --jinja -m model.gguf`) | `http://localhost:8080/v1` |
| vLLM | `http://localhost:8000/v1` |
| LM Studio | `http://localhost:1234/v1` |
| LocalAI | `http://localhost:8080/v1` |

From inside Docker, write `host.docker.internal` in place of `localhost`. llama.cpp needs `--jinja`
for tool calls.

## Hosted services

A hosted model is never required. If you want one, add its address and your key the same way, as
long as it offers an OpenAI-compatible interface. The key is stored encrypted. Keep in mind that
everything a teammate reads then goes to that service, and that the service may charge you.

## Settings of a model server

- **Answers at the same time** limits how many requests run in parallel. For a local model, 1 or 2
  is usually fastest.
- **Context size** is set per teammate. More of it remembers more of a task and needs more memory.
- A task moves to **Needs attention** when the model cannot be reached after several tries. Resume
  it when the server is back; it continues where it stopped.
