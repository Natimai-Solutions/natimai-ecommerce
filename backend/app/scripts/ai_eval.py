"""Evaluation of the product sheet prompt on 30 frozen fact sheets.

Run by hand, never in CI: every case is a paid Claude call. It needs
``ANTHROPIC_API_KEY`` in the environment and an explicit ``--yes`` (the
estimated cost is printed first)::

    cd backend
    uv run python -m app.scripts.ai_eval                 # estimate only
    uv run python -m app.scripts.ai_eval --yes           # all 30 cases
    uv run python -m app.scripts.ai_eval --yes --only laptop-business,thin-cable
    uv run python -m app.scripts.ai_eval --yes --model claude-sonnet-5-5 --effort low

For each case it sends the same request as the shop (``call_structured``,
same prompt, same schema), runs the checker, and prints one line: blocking
issues, warnings, ``insufficient_data`` against the expectation, cost. The
full answers go to a JSON report (``--out``) a human reads before changing
``PROMPT_VERSION``. The fact sheets are frozen in ``ai_eval_set.json``
(synthetic products: no price, no stock); compare two prompts on the same
file. The database is not touched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.features.ai_writing import client, costs, prompts
from app.features.ai_writing.facts import Fact, FactSheet
from app.features.ai_writing.schemas import ProductCopy
from app.features.ai_writing.validate import check_draft

EVAL_SET = Path(__file__).with_name("ai_eval_set.json")


def load_cases(path: Path = EVAL_SET) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data["cases"])


def sheet_of(case: dict[str, Any]) -> FactSheet:
    """The frozen sheet of a case, as the shop would have built it."""
    sheet = FactSheet(
        facts=[Fact(**f) for f in case["facts"]],
        human=[Fact(**f) for f in case["human"]],
        has_icecat=case["has_icecat"],
        linked=case["linked"],
        suspicious=case["suspicious"],
        source_texts=case["source_texts"],
        variant_values=case["variant_values"],
        current={},
    )
    for fact in (*sheet.facts, *sheet.human):
        sheet.index.add(f"{fact.label} {fact.value}")
    return sheet


async def run_case(
    case: dict[str, Any], *, model: str, effort: str, style: str
) -> dict[str, Any]:
    sheet = sheet_of(case)
    result = await client.call_structured(
        system=prompts.system_blocks(style),
        user=prompts.product_user_turn(
            sheet.render(), human_facts=sheet.render_human()
        ),
        schema=ProductCopy,
        model=model,
        effort=effort,
    )
    report: dict[str, Any] = {
        "id": case["id"],
        "kind": case["kind"],
        "status": result.status,
        "error_code": result.error_code,
        "model_served": result.model_served,
        "cost_usd": str(result.cost_usd) if result.cost_usd is not None else None,
    }
    if not isinstance(result.output, ProductCopy):
        return report
    copy = result.output
    fields = copy.draft_fields()
    issues = check_draft(fields, copy.facts_by_field(), sheet)
    expected = case["expect"].get("insufficient")
    report.update(
        insufficient_data=copy.insufficient_data,
        insufficient_as_expected=expected is None or copy.insufficient_data == expected,
        fields=fields,
        missing_facts=copy.missing_facts,
        blocking=[i.as_dict() for i in issues if i.blocking],
        warnings=[i.as_dict() for i in issues if not i.blocking],
    )
    return report


def _line(report: dict[str, Any]) -> str:
    if report["status"] != "succeeded" or "blocking" not in report:
        return f"{report['id']:<22} {report['status']:<9} {report['error_code']}"
    flag = "" if report["insufficient_as_expected"] else "  INSUFFICIENT≠EXPECTED"
    return (
        f"{report['id']:<22} ok        blocking={len(report['blocking'])} "
        f"warnings={len(report['warnings'])} cost={report['cost_usd']}{flag}"
    )


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--yes", action="store_true", help="really call Claude")
    parser.add_argument("--only", default="", help="comma-separated case ids")
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument("--effort", default="medium", choices=("low", "medium", "high"))
    parser.add_argument("--style", default="", help="house style notes")
    parser.add_argument("--out", default="ai_eval_report.json")
    args = parser.parse_args(argv)

    cases = load_cases()
    if args.only:
        wanted = {c.strip() for c in args.only.split(",") if c.strip()}
        cases = [c for c in cases if c["id"] in wanted]
    estimate = costs.estimate(args.model) * len(cases)
    print(
        f"{len(cases)} case(s), model {args.model}, effort {args.effort}: "
        f"at most ≈ {estimate:.2f} USD."
    )
    if not args.yes:
        print("Estimate only: add --yes to call Claude.")
        return 0
    if not client.api_key_present():
        print("ANTHROPIC_API_KEY is not set in the environment.", file=sys.stderr)
        return 2

    reports = []
    for case in cases:
        report = await run_case(
            case, model=args.model, effort=args.effort, style=args.style
        )
        print(_line(report))
        reports.append(report)

    total = sum(Decimal(r["cost_usd"]) for r in reports if r.get("cost_usd"))
    blocked = sum(1 for r in reports if r.get("blocking"))
    wrong = sum(1 for r in reports if r.get("insufficient_as_expected") is False)
    print(
        f"\nTotal {total:.4f} USD; {blocked} case(s) with a blocking issue; "
        f"{wrong} case(s) with an unexpected insufficient_data."
    )
    Path(args.out).write_text(
        json.dumps(
            {
                "prompt_version": prompts.PROMPT_VERSION,
                "model": args.model,
                "effort": args.effort,
                "reports": reports,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"Report written to {args.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
