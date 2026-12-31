import argparse
import os
from functools import partial
from pathlib import Path

from dotenv import load_dotenv

from .pipeline import run


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main():
    parser = argparse.ArgumentParser(description="Research a topic and save a cited report.")
    parser.add_argument("topic", type=str.strip)
    parser.add_argument("--max-subtasks", type=positive, default=3)
    parser.add_argument("--max-agent-steps", type=positive, default=5)
    parser.add_argument("--output", type=Path, default=Path("research_result.md"))
    args = parser.parse_args()
    if not args.topic:
        parser.error("topic cannot be blank")
    load_dotenv(Path.cwd() / ".env")
    required = ("HF_TOKEN", "HF_MODEL_ID", "FIRECRAWL_API_KEY")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        parser.error("Set " + ", ".join(missing))

    from .providers import firecrawl, generate, investigate, model_from_env

    model = model_from_env()
    with firecrawl(os.environ["FIRECRAWL_API_KEY"].strip()) as tools:
        report = run(args.topic, partial(generate, model),
                     partial(investigate, model, tools, args.max_agent_steps),
                     args.max_subtasks)
    args.output.write_text(report, encoding="utf-8")
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
