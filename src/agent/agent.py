"""Fuel-margin analyst agent: Gemini + a single read-only `run_sql` tool.

Usage:
    python src/agent/agent.py                 # interactive, queries Snowflake (AGENT_READONLY role)
    python src/agent/agent.py --local         # same, against the local DuckDB marts (no credits)
    python src/agent/agent.py "Which product had the worst margin last quarter?"
    python src/agent/agent.py --list-models

Backend: Snowflake when SNOWFLAKE_ACCOUNT is set in .env, otherwise local DuckDB.
"""
import datetime as dt
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sql_tool import DuckDBReadOnlySQL, SnowflakeReadOnlySQL  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MARTS_DB = ROOT / "data" / "marts.duckdb"
MAX_TOOL_CALLS = 8
DEFAULT_MODEL = "gemini-flash-lite-latest"
RETRIES = 3  # the free tier sometimes answers 503 (high demand)

EXAMPLES = [
    "Which product had the worst margin last quarter?",
    "Compare margin per gallon by region in 2025.",
    "Show the monthly margin per gallon for diesel in 2026.",
    "Which customer segment generated the most margin overall?",
    "In which month did gasoline have its lowest margin per gallon?",
]

console = Console()

SYSTEM_PROMPT = """You are a financial analyst for a fuel distributor. You answer questions about
sales margins by querying a database with the `run_sql` tool. Write {dialect}.

Data facts:
- Sales are SYNTHETIC; spot and crude prices are real EIA data.
- Data covers {start} to {end}.
- {quarter_note}
- margin_usd = revenue_usd - cost_usd. Cost per gallon = WTI crude price on the sale date
  + a fixed operating cost per product (dim_product.opex_usd_gal, an assumption).
- year_quarter looks like '2025-Q3'; year_month looks like '2025-07'.
- Products: jet_fuel, diesel, gasoline. Regions: Gulf Coast, New York Harbor, Los Angeles.

Tables:
{schema}

How to work:
- Prefer mart_margin_monthly (pre-aggregated). Use fct_sales + dimensions only when you need
  customer or daily detail.
- To compare margins, use weighted ratios: SUM(margin_usd) / SUM(volume_gal) or
  SUM(margin_usd) / SUM(revenue_usd). Never average percentages.
- "Last quarter" means the latest quarter in the data. If it is incomplete, say so and also
  give the last complete quarter.
- Never invent numbers: every figure must come from a query result. If a query fails, fix it
  and retry.
- Answer in the user's language, briefly: the answer first, then the key numbers, then one
  line saying which table you used.
"""


def quarter_note(end: dt.date) -> str:
    """State explicitly whether the latest quarter is complete (models get this wrong)."""
    q = (end.month - 1) // 3 + 1
    quarter_end = dt.date(end.year + (q == 4), (q * 3) % 12 + 1, 1) - dt.timedelta(days=1)
    latest = f"{end.year}-Q{q}"
    if end >= quarter_end:
        return f"The latest quarter, {latest}, is complete."
    prev = f"{end.year}-Q{q - 1}" if q > 1 else f"{end.year - 1}-Q4"
    return (f"The latest quarter, {latest}, is INCOMPLETE (it ends {quarter_end}, data stops {end}). "
            f"The last complete quarter is {prev}.")


def ask(chat, question: str) -> str:
    for attempt in range(1, RETRIES + 1):
        try:
            with console.status("[cyan]Thinking...", spinner="dots"):
                return chat.send_message(question).text
        except errors.APIError as e:
            # 503 = model overloaded; 429 = free-tier rate limit (requests per minute)
            if e.code not in (429, 503):
                raise
            if attempt == RETRIES:
                return (f"**Gemini is unavailable right now ({e.code}).** Try again in a minute, "
                        "or set another model with `GEMINI_MODEL` in `.env` (see `--list-models`).")
            wait = 40 if e.code == 429 else 5 * attempt
            reason = "rate limit reached" if e.code == 429 else "model busy"
            console.print(f"[yellow]  Gemini {reason}, retrying in {wait}s...[/]")
            time.sleep(wait)


def build_chat(client, model: str, sql):
    def run_sql(query: str) -> dict:
        """Run ONE read-only SELECT query on the fuel-margin marts tables.

        Returns up to 200 rows as {"columns", "rows", "truncated"}, or {"error"}.

        Args:
            query: A single SELECT (or WITH ... SELECT) statement.
        """
        console.print(Panel(Syntax(" ".join(query.split()), "sql", word_wrap=True, theme="ansi_dark"),
                            title="run_sql", title_align="left", border_style="dim"))
        result = sql.run(query)
        if "error" in result:
            console.print(f"[red]  error: {result['error'][:200]}[/]")
        else:
            more = " (truncated)" if result["truncated"] else ""
            console.print(f"[dim]  -> {len(result['rows'])} rows{more}[/]")
        return result

    start, end = sql.date_range()
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT.format(
            start=start, end=end, quarter_note=quarter_note(end), schema=sql.describe_schema(),
            dialect=sql.dialect),
        tools=[run_sql],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(
            maximum_remote_calls=MAX_TOOL_CALLS),
    )
    return client.chats.create(model=model, config=config)


def show_examples():
    table = Table(show_header=False, box=None, padding=(0, 1))
    for i, q in enumerate(EXAMPLES, 1):
        table.add_row(f"[bold cyan]{i}[/]", q)
    console.print(table)
    console.print("[dim]Type a number, or any question (English or Spanish). "
                  "'?' shows this list, 'q' quits.[/]")


def answer(chat, question: str):
    console.print(f"\n[bold]Q:[/] {question}")
    console.print(Panel(Markdown(ask(chat, question)), title="Answer",
                        title_align="left", border_style="green"))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv(ROOT / ".env")
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("GEMINI_API_KEY is missing in .env (get one at https://aistudio.google.com).")
    client = genai.Client(api_key=api_key)

    if "--list-models" in sys.argv:
        for m in client.models.list():
            if "generateContent" in (m.supported_actions or []):
                print(m.name)
        return

    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    question = " ".join(a for a in sys.argv[1:] if not a.startswith("--"))
    use_snowflake = "--local" not in flags and bool(os.environ.get("SNOWFLAKE_ACCOUNT"))

    if use_snowflake:
        with console.status("[cyan]Connecting to Snowflake...", spinner="dots"):
            sql = SnowflakeReadOnlySQL()
    else:
        if not MARTS_DB.exists():
            sys.exit(f"{MARTS_DB} not found. Run: python src/build_warehouse.py")
        sql = DuckDBReadOnlySQL(MARTS_DB)

    model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    chat = build_chat(client, model, sql)
    start, end = sql.date_range()

    console.print(Panel(
        f"Ask about fuel sales margins. Data: {start} to {end} "
        "(EIA prices are real, sales are synthetic).\n"
        f"[dim]Model: {model} | {sql.label}[/]",
        title="[bold]Fuel Margin Analyst[/]", border_style="cyan"))

    if question:
        answer(chat, question)
        return

    show_examples()
    while True:
        try:
            q = console.input("\n[bold green]> [/]").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("q", "quit", "exit"):
            break
        if q in ("?", "help"):
            show_examples()
        elif q.isdigit() and 1 <= int(q) <= len(EXAMPLES):
            answer(chat, EXAMPLES[int(q) - 1])
        elif q:
            answer(chat, q)


if __name__ == "__main__":
    main()
