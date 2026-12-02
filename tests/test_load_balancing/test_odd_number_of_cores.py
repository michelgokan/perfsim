"""Regression test for the load balancer on a host with an odd number of cores.

PerfSim groups the cores of a host in pairs (two hardware threads of one physical core). With an odd number of cores
the last pair has one core only. When that pair was the busiest one and none of its threads could be moved, the loop
in ``CPU.load_balance_threads_among_runqueues`` never ended: it stopped only after trying the second core of a pair,
and this pair has no second core. Five requests that arrive together on three cores were enough to get there.

The test does not prescribe where the load balancer puts the threads. It checks that the simulation ends and that the
response times are possible: no request is faster than one that has a core to itself, and none is slower than one
that shares a single core with all the others for its whole life.
"""
import signal

import pytest

from tests.test_cfs_bandwidth.test_cpu_limit_as_quota import FULL, MS, _latencies_ns

CPU_MS = 20          # CPU time of one request
TIME_LIMIT_S = 60    # a simulation of this size takes well under a second


@pytest.fixture
def must_end():
    """Fail the test instead of waiting forever if the simulation does not end (the defect was an endless loop)."""
    def give_up(signum, frame):
        raise AssertionError("the simulation did not end within %d s" % TIME_LIMIT_S)

    before = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(TIME_LIMIT_S)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


@pytest.mark.parametrize("cores, requests", [(3, 5), (3, 9), (5, 7), (7, 12)])
def test_requests_on_an_odd_number_of_cores_all_finish(must_end, cores, requests):
    latencies = _latencies_ns(CPU_MS, -1, parallel_users=requests, cores=cores)
    alone = CPU_MS * MS / FULL
    assert len(latencies) == requests
    assert min(latencies) >= alone * (1 - 1e-6)
    assert max(latencies) <= requests * alone * (1 + 1e-6)
