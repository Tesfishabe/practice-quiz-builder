"""Throughput test against the private vLLM server (run from inside the web container):

    docker compose exec web python bench.py 1 4 8

For each concurrency level it sends that many identical quiz requests at the same time
and reports per-request latency and total output tokens per second."""
import concurrent.futures as cf
import pathlib
import statistics
import sys
import time

import llm

LESSON = pathlib.Path("sample_lesson.txt").read_text() if pathlib.Path("sample_lesson.txt").exists() else (
    "A primary key uniquely identifies each row in a table. A foreign key is a column that refers "
    "to the primary key of another table. Normalization reduces redundancy by splitting data into "
    "related tables.")


def run(level: int):
    start = time.perf_counter()
    with cf.ThreadPoolExecutor(level) as ex:
        results = list(ex.map(lambda _: llm.generate_quiz(LESSON, 3, user_id=0), range(level)))
    wall = time.perf_counter() - start
    lat = [r["elapsed_ms"] / 1000 for r in results]
    toks = sum(r["completion_tokens"] or 0 for r in results)
    print(f"| {level} | {statistics.mean(lat):.1f} | {max(lat):.1f} | {wall:.1f} | {toks} | {toks / wall:.1f} |")


if __name__ == "__main__":
    levels = [int(x) for x in sys.argv[1:]] or [1, 4]
    print(f"Model: {llm.MODEL}")
    print("| concurrent requests | mean latency (s) | max latency (s) | wall time (s) | output tokens | tokens/s |")
    print("|---|---|---|---|---|---|")
    for level in levels:
        run(level)
