"""Build/plan run API route."""
from __future__ import annotations

import threading

from flask import Flask, jsonify, request

from llcode.services.api import api_error, api_success
from llcode.ui.execution import ExecutionTracker
from llcode.ui.runtime import AppRuntime, DATA_DIR


def register_run_routes(
    app: Flask,
    runtime: AppRuntime,
    execution: ExecutionTracker,
) -> None:
    @app.post("/api/run")
    def api_run():
        if execution.state["status"] == "running":
            return jsonify(api_error("execution_running", "已有任务在运行")), 400

        runtime.ensure_initialized()
        assert runtime.cfg is not None and runtime.memory is not None and runtime.detected is not None

        data = request.json or {}
        task = (data.get("task") or "").strip()
        mode = (data.get("mode") or "plan").strip()
        project = (data.get("project") or runtime.memory.core.current_project).strip()
        if not task:
            return jsonify(api_error("empty_task", "任务描述为空")), 400

        rec = execution.reset(task, mode)
        execution.service.log(rec.execution_id, f"🚀 运行任务: {task} (mode={mode}, project={project})")

        def run():
            try:
                from llcode.cli import (
                    _build_simple_plan,
                    _is_runnable,
                    _run_task_with_context,
                    init_memory,
                )
                from llcode.orchestrator import RunRecorder, execute_plan
                from llcode.orchestrator.dag import TaskStatus

                mem = init_memory(runtime.cfg, project)
                tasks = _build_simple_plan(task, mode, runtime.detected)
                runs_root = DATA_DIR / "runs"
                runs_root.mkdir(parents=True, exist_ok=True)
                recorder = RunRecorder(runs_root)
                recorder.write_plan(
                    task=task,
                    mode=mode,
                    project=project,
                    tasks=tasks,
                )
                rec.run_id = recorder.run_id

                if mode == "plan":
                    tasks[0].status = TaskStatus.RUNNING
                    recorder.event("started", task=tasks[0], message="plan-only run started")
                    tasks[0].status = TaskStatus.COMPLETED
                    recorder.event("completed", task=tasks[0], message="plan written")
                    recorder.write_summary(
                        task=task,
                        mode=mode,
                        project=project,
                        tasks=tasks,
                    )
                    mem.add_episodic(
                        project=project,
                        user_message=task,
                        agents=["self"],
                        action="plan-only run",
                        result=f"计划已写入 {recorder.plan_path}",
                        success=True,
                    )
                    rec.reply = f"📝 计划已生成：{recorder.plan_path}"
                    execution.service.log(rec.execution_id, f"📝 计划已写入: {recorder.plan_path}")
                    rec.status = "completed"
                    execution.service.touch(rec.execution_id)
                    return

                runnable = [t for t in tasks if _is_runnable(runtime.detected, t.agent)]
                if len(runnable) != len(tasks):
                    missing = [t.agent for t in tasks if not _is_runnable(runtime.detected, t.agent)]
                    raise ValueError(f"不可执行 agent: {', '.join(sorted(set(missing)))}")

                result = execute_plan(
                    tasks,
                    lambda a, t, c: _run_task_with_context(
                        a,
                        t,
                        c,
                        cfg=runtime.cfg,
                        recorder=recorder,
                    ),
                    max_concurrency=runtime.cfg.orchestrator.max_concurrency,
                    on_event=lambda ev, st: (
                        recorder.event(ev, task=st, message=st.error),
                        execution.event_sink(rec.execution_id).on_event(ev, st),
                    ),
                )
                recorder.write_summary(
                    task=task,
                    mode=mode,
                    project=project,
                    tasks=tasks,
                    result=result,
                )
                mem.add_episodic(
                    project=project,
                    user_message=task,
                    agents=[t.agent for t in tasks],
                    action="build run",
                    result=result.summary,
                    success=result.success,
                )
                rec.reply = result.summary
                rec.status = "completed" if result.success else "failed"
                if not result.success:
                    rec.error = "部分子任务执行失败"
                execution.service.touch(rec.execution_id)
            except Exception as e:  # noqa: BLE001
                rec.status = "failed"
                rec.error = str(e)
                execution.service.touch(rec.execution_id)
                execution.service.log(rec.execution_id, f"✗ 错误: {e}")

        threading.Thread(target=run, daemon=True).start()
        return jsonify(api_success({"status": "processing", "execution_id": rec.execution_id}))
