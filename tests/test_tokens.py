"""Model routing profiles, --brief output size and the one-shot `qlab run` (all offline)."""
import re
import shutil
from pathlib import Path

import pytest
import yaml

from qlab import cli, models
from qlab.core import integrity
from qlab.core.lab import Lab

REPO = Path(__file__).resolve().parent.parent
HID = "btc-sma-50-200"
CHEAP_DROIDS = ("registrar", "backtester", "trader", "lab-status")


def q(lab_dir, *argv):
    return cli.main(["--root", str(lab_dir), *argv])


def token(lab_dir, hid):
    lab = Lab(lab_dir)
    from qlab.core.loader import build_context
    return cli.draft_token(lab, build_context(lab), hid)[1]


def front(path):
    return models.read_frontmatter_models(Path(path).read_text(encoding="utf-8"))


def body(path):
    return Path(path).read_text(encoding="utf-8").split("---", 2)[2]


@pytest.fixture
def droid_lab(lab_dir):
    shutil.copytree(REPO / ".factory" / "droids", lab_dir / ".factory" / "droids")
    return lab_dir


# -- model profiles ----------------------------------------------------------------------------

def test_profiles_route_by_job_weight(droid_lab):
    cfg = models.settings(Lab(droid_lab).config)
    assert cfg["profile"] == "budget"
    tiers = cfg["tiers"]
    budget, balanced, quality = (models.resolve(cfg, p) for p in ("budget", "balanced", "quality"))
    # every droid on the cheap tier, except the red team, pinned to another vendor's cheap model
    assert {t["model"] for d, t in budget.items() if d != "redteam"} == {tiers["cheap"]["model"]}
    for plan in (budget, balanced, quality):
        for d in CHEAP_DROIDS:
            assert plan[d]["model"] == tiers["cheap"]["model"]
    assert balanced["auditor"]["model"] == balanced["researcher"]["model"] == tiers["mid"]["model"]
    assert quality["auditor"]["model"] == tiers["mid"]["model"]
    assert quality["researcher"]["model"] == tiers["strong"]["model"]
    # the strong tier is used by the researcher only
    assert [d for d, t in quality.items() if t["model"] == tiers["strong"]["model"]] == ["researcher"]


def test_apply_rewrites_only_frontmatter_and_is_deterministic(droid_lab, capsys):
    ddir = droid_lab / ".factory" / "droids"
    bodies = {p.name: body(p) for p in ddir.glob("*.md")}
    assert q(droid_lab, "models", "apply", "--profile", "quality") == 0
    assert front(ddir / "researcher.md")["model"] == "claude-opus-5-5"
    assert front(ddir / "researcher.md")["reasoningEffort"] == "high"
    assert front(ddir / "auditor.md")["model"] == "claude-sonnet-5-5"
    assert front(ddir / "trader.md")["model"] == "claude-haiku-5-5"
    assert {p.name: body(p) for p in ddir.glob("*.md")} == bodies  # prompts untouched
    assert q(droid_lab, "models", "apply", "--profile", "budget") == 0
    via_quality = {p.name: p.read_bytes() for p in ddir.glob("*.md")}
    assert q(droid_lab, "models", "apply", "--profile", "budget") == 0
    assert {p.name: p.read_bytes() for p in ddir.glob("*.md")} == via_quality  # idempotent
    # same bytes as the committed default (budget) files: path independent
    assert via_quality == {p.name: p.read_bytes() for p in (REPO / ".factory" / "droids").glob("*.md")}
    # frontmatter keeps tools and name; model sits before tools
    text = (ddir / "trader.md").read_text(encoding="utf-8")
    assert text.index("model:") < text.index("reasoningEffort:") < text.index("tools:")


def test_inherit_profile_drops_reasoning_effort(droid_lab):
    ddir = droid_lab / ".factory" / "droids"
    assert q(droid_lab, "models", "apply", "--profile", "inherit") == 0
    for p in ddir.glob("*.md"):
        fm = front(p)
        assert fm["model"] == "inherit" and fm["reasoningEffort"] is None
        assert "reasoningEffort" not in p.read_text(encoding="utf-8")


def test_check_and_dry_run_write_nothing(droid_lab):
    ddir = droid_lab / ".factory" / "droids"
    before = {p.name: p.read_bytes() for p in ddir.glob("*.md")}
    assert q(droid_lab, "models", "apply", "--check") == 0              # default profile already applied
    assert q(droid_lab, "models", "apply", "--profile", "quality", "--check") == 1
    assert q(droid_lab, "models", "apply", "--profile", "quality", "--dry-run") == 0
    assert q(droid_lab, "models", "show", "--profile", "balanced") == 0
    assert {p.name: p.read_bytes() for p in ddir.glob("*.md")} == before


def test_bad_profile_values_rejected(droid_lab):
    assert q(droid_lab, "models", "apply", "--profile", "nope") == 2
    cfg = models.settings({"models": {"profiles": {"x": {"auditor": {"model": "Bad Model!"}}}}})
    with pytest.raises(models.ModelsError):
        models.resolve(cfg, "x")
    cfg = models.settings({"models": {"profiles": {"x": {"auditor": {"model": "claude-haiku-5-5",
                                                                     "reasoningEffort": "extreme"}}}}})
    with pytest.raises(models.ModelsError):
        models.resolve(cfg, "x")
    cfg = models.settings({"models": {"profiles": {"x": {"auditor": "no-such-tier"}}}})
    with pytest.raises(models.ModelsError):
        models.resolve(cfg, "x")
    # BYOK ids pass format validation (the exact id comes from the user's own settings)
    cfg = models.settings({"models": {"profiles": {"x": {"auditor": {"model": "custom:My-Model-0"}}}}})
    assert models.resolve(cfg, "x")["auditor"]["model"] == "custom:My-Model-0"


def test_committed_droids_match_default_profile():
    plan = models.resolve(models.settings(Lab(REPO).config))
    rows = models.apply(REPO / ".factory" / "droids", plan, write=False)
    assert rows and all(r["status"] == "ok" for r in rows), rows
    assert {p.stem for p in (REPO / ".factory" / "droids").glob("*.md")} == set(plan)


def test_lab_yaml_tiers_use_snapshot_ids():
    cfg = models.settings(yaml.safe_load((REPO / "lab.yaml").read_text(encoding="utf-8")))
    for tier in cfg["tiers"].values():
        assert tier["model"] in models.DOCUMENTED_SNAPSHOT


# -- brief output ------------------------------------------------------------------------------

def test_cap_text_hard_limit():
    long = "\n".join(f"line {i} " + "x" * 90 for i in range(200))
    out = cli.cap_text(long)
    assert len(out) <= cli.BRIEF_CAP < 1500 and "more line(s)" in out
    assert cli.cap_text("short") == "short"


def test_brief_outputs_are_small(lab_dir, capsys):
    assert q(lab_dir, "run", HID, "--confirm", token(lab_dir, HID), "--brief") in (0, 3)
    out = capsys.readouterr().out
    assert len(out) < 1500 and "VERDICT" in out and "not investment advice" in out
    assert str(lab_dir) not in out  # relative paths only
    for argv in (("status", "--brief"), ("audit", "--brief"), ("verify", "--brief"),
                 ("report", HID, "--brief")):
        assert q(lab_dir, *argv) == 0
        assert len(capsys.readouterr().out) < 1500


def test_brief_audit_capped_with_many_hypotheses(lab_dir, capsys):
    import yaml as y
    base = y.safe_load((lab_dir / "examples" / "btc-sma-50-200.yaml").read_text())
    for i in range(40):
        spec = dict(base, id=f"many-hypotheses-variant-{i:02d}")
        (lab_dir / "hypotheses" / f"{spec['id']}.yaml").write_text(y.safe_dump(spec))
        assert q(lab_dir, "seal", spec["id"], "--confirm", token(lab_dir, spec["id"])) == 0
    capsys.readouterr()
    assert q(lab_dir, "status", "--brief") == 0
    out = capsys.readouterr().out
    assert len(out) <= cli.BRIEF_CAP and "more line(s)" in out
    assert q(lab_dir, "status") == 0
    assert len(capsys.readouterr().out) > cli.BRIEF_CAP  # full mode is not truncated


# -- one-shot run ------------------------------------------------------------------------------

def test_run_one_shot_seals_backtests_reports_audits(lab_dir, capsys):
    rc = q(lab_dir, "run", HID, "--confirm", token(lab_dir, HID), "--brief")
    out = capsys.readouterr().out
    assert rc in (0, 3)
    lab = Lab(lab_dir)
    led = integrity.Ledger(lab.ledger_path)
    assert len(led.find("seal", HID, "insample")) == 1 and len(led.find("run", HID, "insample")) == 1
    assert lab.report_path(HID).exists() and (lab_dir / "reports" / "audit.json").exists()
    assert re.search(r"SEALED .* attempt=1", out) and "AUDIT integrity: OK" in out
    assert integrity.verify_lab(lab)["ok"]
    # second call: already sealed, run refused (one run per seal), nothing new in the ledger
    n = len(led.entries())
    assert q(lab_dir, "run", HID, "--brief") == 1   # already run: refused, no confirm needed to refuse
    assert len(integrity.Ledger(lab.ledger_path).entries()) == n


def test_run_sealed_only_refuses_unsealed_draft(lab_dir, capsys):
    assert q(lab_dir, "run", HID, "--sealed-only", "--brief") == 1
    assert not Lab(lab_dir).sealed_path(HID, "insample").exists()
    assert q(lab_dir, "seal", HID, "--confirm", token(lab_dir, HID)) == 0
    assert q(lab_dir, "run", HID, "--sealed-only", "--brief") in (0, 3)
    assert "already sealed" in capsys.readouterr().out


# -- skills and droids stay lean ---------------------------------------------------------------

BRIEF_CMDS = re.compile(r"qlab (run|backtest|audit|status|verify|paper|show)\b[^`]*")


def test_skills_and_droids_use_brief_and_stay_short():
    files = list((REPO / ".factory" / "skills").glob("*/SKILL.md")) + list((REPO / ".factory" / "droids").glob("*.md"))
    for f in files:
        text = f.read_text(encoding="utf-8")
        blanket = "always with `--brief`" in text
        for m in BRIEF_CMDS.finditer(text):
            assert blanket or "--brief" in m.group(0), f"{f.name}: {m.group(0)}"
        assert len(text) < 2200, f"{f.name} is {len(text)} chars; keep skills and droids short"
    agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert len(agents) < 3500 and "--brief" in agents
