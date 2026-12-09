"""Unit tests for the hardened Optimizer agent and CSV normalization."""
from __future__ import annotations

import pytest

from agents.optimizer import (
    optimize,
    optimize_csv_text,
    parse_metrics_csv,
    parse_metrics_csv_file,
    parse_metrics_csv_text,
)


def test_parse_metrics_csv_text_handles_bom_currencies_and_aliases():
    csv_text = (
        "\ufeffAd Name,Channel,Impressions,Clicks,Amount Spent,Orders,Sales\n"
        "ad-1,Meta Feed,\"10,000\",300,$150.50,20,\"$900.00\"\n"
        "ad-2,Snapchat,8000,200,SAR 100,12,SAR 600\n"
        "ad-3,TikTok,200,5,AED 10,0,AED 0\n"
    )
    rows = parse_metrics_csv_text(csv_text, target_roas=3.0)
    assert len(rows) == 3
    assert rows[0].variant_id == "ad-1"
    assert rows[0].spend == 150.5
    assert rows[0].revenue == 900.0
    assert rows[0].classification == "winner"
    assert rows[0].action == "scale"
    assert rows[2].classification == "learning"
    assert rows[2].action == "gather_data"
    assert rows[2].sample_sufficient is False


def test_parse_metrics_csv_text_rejects_malformed_and_negative():
    with pytest.raises(ValueError):
        parse_metrics_csv_text("")
    with pytest.raises(ValueError):
        parse_metrics_csv_text("foo,bar\n1,2\n")
    with pytest.raises(ValueError):
        parse_metrics_csv_text("variant_id,impressions,clicks,spend\na,1000,50,-10\n")
    with pytest.raises(ValueError):
        parse_metrics_csv_text("variant_id,impressions,clicks,spend\na,notanumber,50,10\n")


def test_parse_metrics_csv_file_and_long_csv_string(tmp_path):
    p = tmp_path / "metrics.csv"
    p.write_text(
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        "v1,meta_feed,5000,150,50,10,300\n",
        encoding="utf-8",
    )
    rows = parse_metrics_csv_file(p)
    assert len(rows) == 1 and rows[0].roas == 6.0

    # Safe heuristic accepts Path and file path, and also long inline CSV (>300 chars) without OSError
    assert len(parse_metrics_csv(p)) == 1
    long_inline = (
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        + "\n".join(f"v-{i},meta_feed,2000,60,20,4,120" for i in range(15))
    )
    assert len(long_inline) > 300
    res = optimize(long_inline)
    assert res["summary"]["variants"] == 15
    assert res["summary"]["blended_roas"] == 6.0


def test_optimize_csv_text_never_reads_files(tmp_path):
    secret_file = tmp_path / "secret.csv"
    secret_file.write_text(
        "variant_id,platform,impressions,clicks,spend,conversions,revenue\n"
        "leaked,meta,1000,50,10,5,100\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        optimize_csv_text(str(secret_file))
