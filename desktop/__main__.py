import argparse
from pathlib import Path

from .core import RunConfig
from .engine import TestEngine
from .mock import FAULTS, Faults, mock_devices
from .reports import export
from .storage import Store


def main():
    parser = argparse.ArgumentParser(description="GNSS 灵敏度测试")
    parser.add_argument("--mock", action="store_true", help="运行合成设备的命令行闭环")
    parser.add_argument("--workflow-mock", choices=("quick", "fixed", "search"),
                        help="运行 v0.2 共用工作流的 Mock 验收")
    parser.add_argument("--start-power", type=int, default=-120)
    parser.add_argument("--quick-count", type=int, choices=(1, 3, 5), default=1)
    parser.add_argument("--output", type=Path, default=Path("results/mock"))
    parser.add_argument("--min-power", type=int, default=-122)
    parser.add_argument("--max-levels", type=int, default=3)
    parser.add_argument("--search-precision", type=float, default=0.5, help="正式搜索区间精度 (dB)")
    parser.add_argument("--fault", action="append", choices=FAULTS, default=[])
    args = parser.parse_args()
    if args.workflow_mock:
        from .mock import WorkflowMock
        from .stage4_fixed import TaskStop, TestPlan, run_task
        from .stage45_reports import export_stage45
        from threading import Event

        plan = TestPlan(args.start_power, 0, 0, "Mock static", "Mock calibration",
                        mode=args.workflow_mock, minimum_dbm=args.min_power,
                        maximum_levels=args.max_levels, quick_count=args.quick_count, settle_s=0, mock=True,
                        search_precision_db=args.search_precision)
        stop = TaskStop(Event(), plan.task_timeout_s)
        result = run_task(plan, *WorkflowMock.build(stop, plan.power_dbm), args.output, stop)
        report, _ = export_stage45(args.output)
        print(f"MOCK {result['status']} {result['reason']} | {report}")
        return int(result["status"] != "FINISHED")
    if not args.mock:
        from .app import launch
        return launch()
    config = RunConfig(args.min_power, args.max_levels)
    with Store(args.output / "run.sqlite") as store:
        run = store.create_run(config)
        result = TestEngine(store, run, *mock_devices(config, Faults(args.fault))).execute()
        report = export(store, run)
        print(f"MOCK {result['status']} {result['reason']} | {report}")
        return int(result["status"] != "FINISHED")


if __name__ == "__main__":
    raise SystemExit(main())
