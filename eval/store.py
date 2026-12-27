"""PostgreSQL persistence for evaluation run history and item-level evidence."""

import json
from uuid import uuid4


def save_run(connection, *, dataset_hash: str, config_version: str, model: str,
             corpus_version: str | None = None, index_version: str | None = None,
             summary: dict, items: list[dict], comparison_group: str | None = None,
             collection_id: str | None = None) -> str:
    run_id = str(uuid4())
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO eval_runs (run_id, dataset_hash, config_version, corpus_version, index_version, "
            "judge_model, summary, comparison_group, collection_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)",
            (run_id, dataset_hash, config_version, corpus_version, index_version,
             model, json.dumps(summary), comparison_group, collection_id),
        )
        for item in items:
            cursor.execute(
                "INSERT INTO eval_run_items (run_id, item_id, result) VALUES (%s, %s, %s::jsonb)",
                (run_id, item["item_id"], json.dumps(item, ensure_ascii=False)),
            )
    return run_id


def list_runs(connection, comparison_group: str | None = None,
              collection_id: str | None = None) -> list[tuple]:
    """Return run headers in creation order, optionally limited to a comparison group."""
    with connection.cursor() as cursor:
        if collection_id is not None and comparison_group is not None:
            cursor.execute(
                "SELECT run_id, created_at, dataset_hash, config_version, corpus_version, "
                "index_version, judge_model, summary FROM eval_runs "
                "WHERE collection_id = %s AND comparison_group = %s ORDER BY created_at, run_id",
                (collection_id, comparison_group),
            )
        elif collection_id is not None:
            cursor.execute(
                "SELECT run_id, created_at, dataset_hash, config_version, corpus_version, "
                "index_version, judge_model, summary FROM eval_runs "
                "WHERE collection_id = %s ORDER BY created_at, run_id",
                (collection_id,),
            )
        elif comparison_group is None:
            cursor.execute("SELECT run_id, created_at, dataset_hash, config_version, corpus_version, "
                           "index_version, judge_model, summary "
                           "FROM eval_runs ORDER BY created_at, run_id")
        else:
            cursor.execute("SELECT run_id, created_at, dataset_hash, config_version, corpus_version, "
                           "index_version, judge_model, summary "
                           "FROM eval_runs WHERE comparison_group = %s ORDER BY created_at, run_id",
                           (comparison_group,))
        return cursor.fetchall()


def get_run(connection, run_id: str, collection_id: str) -> tuple | None:
    """Load a run header only when it belongs to the authorized collection."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT run_id, created_at, dataset_hash, config_version, corpus_version, "
            "index_version, judge_model, summary FROM eval_runs "
            "WHERE run_id = %s AND collection_id = %s",
            (run_id, collection_id),
        )
        return cursor.fetchone()


def load_run_items(connection, run_id: str) -> list[dict]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT result FROM eval_run_items WHERE run_id = %s ORDER BY item_id", (run_id,))
        return [row[0] for row in cursor.fetchall()]
