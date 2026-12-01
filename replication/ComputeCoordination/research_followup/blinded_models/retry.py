"""Run the frozen collection with fresh process credentials and optional Qwen routing."""

import os
import re

from run import PROVIDERS, ROOT, main

REGIONS = {"cn-beijing", "ap-southeast-1", "us-east-1", "eu-central-1", "ap-northeast-1", "cn-hongkong"}
LEGACY_HOSTS = {"cn-beijing": "dashscope.aliyuncs.com", "ap-southeast-1": "dashscope-intl.aliyuncs.com"}
COMPLETIONS = "/compatible-mode/v1/chat/completions"


def endpoint(region, workspace):
    if not region and not workspace:
        return PROVIDERS["qwen"]["endpoint"]
    if region not in REGIONS:
        raise SystemExit("Set QWEN_API_REGION to an official Alibaba Cloud Model Studio region code.")
    if not workspace and region in LEGACY_HOSTS:
        host = LEGACY_HOSTS[region]
    elif re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", workspace):
        host = f"{workspace}.{region}.maas.aliyuncs.com"
    else:
        raise SystemExit("Set QWEN_WORKSPACE_ID to the Alibaba Cloud workspace DNS label for this region.")
    return f"https://{host}{COMPLETIONS}"


if __name__ == "__main__":
    stress_records = ROOT / "stress" / "records.jsonl"
    if stress_records.is_file() and stress_records.stat().st_size:
        raise SystemExit("The stress bank has consumed the alternative acquisition allocation.")
    PROVIDERS["qwen"]["endpoint"] = endpoint(os.environ.get("QWEN_API_REGION", "").strip(),
                                             os.environ.get("QWEN_WORKSPACE_ID", "").strip())
    main()
