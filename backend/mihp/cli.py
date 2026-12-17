"""Small operator CLI. The web UI covers everything; this is for headless hosts."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .bootstrap import build_services
from .config import Settings
from .services.query import QueryService
from .services.scheduler import configured_interval
from .services.sync import DATA_TYPES
from .xiaomi.auth import QR_SCAN_HINT, MiAuthenticationError


def _services(settings: Settings):
    db, auth, client, engine = build_services(settings)
    db.init()
    return db, auth, client, engine


def cmd_status(settings: Settings, _: argparse.Namespace) -> int:
    db, auth, _, _ = _services(settings)
    query = QueryService(db, settings, auth)
    payload = query.status()
    data = payload["data"]
    print(f"账号：{'已保存登录凭据' if data['account']['configured'] else '未登录'}")
    print(f"最近同步：{data['last_synced_at'] or '从未'}")
    print(f"同步间隔：{configured_interval(settings, db)} 分钟")
    print(f"队列：运行 {data['queue']['running']} / 待处理 {data['queue']['pending']} / 失败 {data['queue']['failed']}")
    print()
    print(f"{'数据类型':<22}{'记录数':>8}  {'最近成功':<26}{'错误'}")
    for row in data["types"]:
        print(
            f"{row['data_type']:<22}{row['rows']:>8}  "
            f"{(row['last_success_at'] or '-'):<26}{row['last_error'] or ''}"
        )
    if not data["types"]:
        print("（无同步记录）")
    return 0


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    db, auth, client, engine = _services(settings)
    types = args.types or list(DATA_TYPES)

    async def run() -> dict:
        try:
            engine.validate_request(types, args.mode, args.start, args.end)
            creds = auth.stored_credentials()
            if not creds:
                raise MiAuthenticationError("请先登录小米账号")
            user_id = creds["user_id"]
            await auth.ensure_session(expected_user_id=user_id)
            results = []
            for data_type in types:
                job_id = db.start_cli_job(user_id, data_type, args.mode, args.start, args.end)
                try:
                    job = db.job_detail(job_id, user_id=user_id)
                    if job is None:
                        raise RuntimeError("无法读取刚创建的同步任务")
                    result = await engine.run_job(job)
                except Exception as exc:
                    status = "blocked" if isinstance(exc, MiAuthenticationError) else "error"
                    db.finish_job(job_id, status, str(exc))
                    raise
                db.finish_job(job_id, "done" if result["status"] == "ok" else "error", result.get("error"))
                results.append(result)
            return {"results": results}
        finally:
            await client.aclose()
            await auth.aclose()

    try:
        result = asyncio.run(run())
    except Exception as exc:  # noqa: BLE001
        print(f"同步失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(item["status"] != "ok" for item in result["results"]))


def cmd_login(settings: Settings, args: argparse.Namespace) -> int:
    db, auth, client, _ = _services(settings)

    async def run() -> int:
        try:
            started = await auth.start_qr()
            print(started.get("tips") or QR_SCAN_HINT)
            print("扫描下面的链接生成的二维码：")
            print(started["login_url"])
            print(f"（{started['expires_in']} 秒内有效）")
            for _ in range(started["expires_in"] // 3):
                await asyncio.sleep(3)
                polled = await auth.poll_qr(started["lp"])
                if polled["status"] == "confirmed":
                    await auth.complete_qr(polled["user_id"], polled["pass_token"])
                    print("登录成功，凭据已加密保存。")
                    return 0
            print("二维码已过期，请重试。", file=sys.stderr)
            return 1
        finally:
            await client.aclose()
            await auth.aclose()

    return asyncio.run(run())


def cmd_serve(settings: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "mihp.main:app",
        host=args.host or settings.host,
        port=args.port or settings.port,
        log_level=settings.log_level.lower(),
    )
    return 0


def cmd_worker(settings: Settings, _: argparse.Namespace) -> int:
    from .services.scheduler import main_async

    asyncio.run(main_async(settings))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mihp", description="Mi Health Pro CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("serve", help="启动 API + Web").set_defaults(func=cmd_serve)
    sub.add_parser("worker", help="启动后台同步 worker").set_defaults(func=cmd_worker)
    sub.add_parser("status", help="查看同步状态").set_defaults(func=cmd_status)
    sub.add_parser("login", help="扫码登录小米账号").set_defaults(func=cmd_login)

    sync = sub.add_parser("sync", help="立即同步")
    sync.add_argument("types", nargs="*", help="数据类型，缺省为全部")
    sync.add_argument("--mode", default="incremental", choices=["incremental", "backfill", "full"])
    sync.add_argument("--start", default=None, help="YYYY-MM-DD")
    sync.add_argument("--end", default=None, help="YYYY-MM-DD")
    sync.set_defaults(func=cmd_sync)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    return int(args.func(settings, args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
