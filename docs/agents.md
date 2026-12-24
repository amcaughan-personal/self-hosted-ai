# Coding agents, and other programs

Use a model for text from OpenCode, a script or any other program.

## A coding agent

Go to the folder of a project you want help with, sign in to AWS (`aws sso login`), then:

```bash
ai opencode --model kimi-k3.1
```

Type what you want in plain English and press Enter. To leave, press Ctrl-C. This one runs on
Amazon Bedrock: nothing to start or stop, and you pay for what
it reads and writes ([prices](https://aws.amazon.com/bedrock/pricing/)). `ai` stops
a session that reaches $5; `--max-cost 1` changes that for one session. The account's budget, in
personal-infra, sends an email at $30 and $50 a month.

### Without OpenCode

`ai agent` is a very small agent of our own, for a computer that has no better one yet. It can only run commands, and it
shows you each one and asks first. `ai opencode` opens it too, if OpenCode isn't installed.

```bash
ai agent "install OpenCode, then check that it starts" --model kimi
```

It's [one file](../connect/src/connect/small_agent.py) that needs only Python 3.9 or newer, so it works without `ai` as
well. Copy it to any computer, and say which model to use, from any company or on that computer:

```bash
export OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_API_KEY=none OPENAI_MODEL=gpt-oss:20b
python3 small_agent.py "install OpenCode"
```

Read each command before you agree: it runs as you, with nothing to hold it back.

## In a script

Nobody is there to be asked, so a script never rents anything unless it's told how much it may spend:

```bash
ai exec z-image --rent 2 -- ai image "a red fox in snow" --count 4
```

This starts the model, runs the command after `--`, and then stops the model, even if the command failed. (With
`ai start ... && ai image ... && ai stop`, a failure would leave the machine running.) `--rent 2` agrees to pay
up to $2, and sets the machine's deadline to match. If the model was already up, it's used and left up. For more
than one command, use a script: `-- ./my-script.sh`.

## From another program

Once a model is up, `ai start` and `ai status` show its address and name, to give any program that can use
OpenAI's API.

[ComfyUI](https://docs.comfy.org/installation/system_requirements) is one. Copy
[vLLM-Omni's nodes](https://github.com/vllm-project/vllm-omni/tree/v0.34.0/apps/ComfyUI-vLLM-Omni) into its
`custom_nodes` folder and start it with `python main.py --cpu`: the rented machine does the work, so yours needs no
GPU. Open an example under *Templates*, *vLLM-Omni*, and give its node that address and model.
