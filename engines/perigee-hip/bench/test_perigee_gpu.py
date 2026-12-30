"""Synthetic PDH samples for the optional Windows benchmark preflight."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import gpu


def mock(other=None,free=20000):
    data=dict(capacity_bytes=24517<<20,peak_bytes=(24517-free)<<20,
              compositor_pids=[42],other_avg_pct=other or {})
    return SimpleNamespace(summary=lambda pid:data,rows=[0]*9,failure=None)


class Preflight(unittest.TestCase):
    def test_monitor_cadence(self):
        with patch.object(gpu, 'radeon', return_value=("gpu", 24576)), \
                patch.object(gpu, 'desktop_processes'), patch.object(gpu, 'Counters'), \
                patch.object(gpu.threading, 'Thread'):
            for interval in (None, 24, 1001, True, 25.5):
                with self.assertRaises(ValueError):
                    gpu.Monitor(period_ms=interval)
            for interval in (25, 50, 200, 1000):
                m = gpu.Monitor() if interval == 200 else gpu.Monitor(period_ms=interval)
                with patch.object(m.halt, 'wait', return_value=True) as wait:
                    m._run()
                    wait.assert_called_once_with(interval / 1000)

    def test_summary_uses_real_peak_pressure_and_rounded_plan_bytes(self):
        data = mock({"pid_1_luid_p_eng_1_engtype_3D": 6.1}, free=17000).summary(-1)
        result = gpu.plan_summary(data, {"device_estimate_bytes": (17000 << 20)+1})
        self.assertEqual(result, dict(quiet=False, busy_pct=6.1, estimate_mib=17001,
                                      spare_mib=17000, headroom_mib=-1))
        self.assertEqual(gpu.plan_summary(mock().summary(-1)), dict(quiet=True,busy_pct=0,spare_mib=20000))
        for v in (None, -10, True, 1.8, "5000"):
            with self.assertRaises(ValueError):
                gpu.plan_summary(data, {"device_estimate_bytes": v})

    def test_measurement_releases_counters_on_failure(self):
        with patch.object(gpu, "Monitor") as monitor:
            with gpu.measurement() as out:
                self.assertEqual(out, (None, {}))
            with self.assertRaises(ValueError), gpu.measurement(idle_wait=1):
                pass
            monitor.assert_not_called()
            m = monitor.return_value
            m.rows = [0] * 9
            m.summary.return_value = mock().summary(-1)
            with self.assertRaisesRegex(RuntimeError, "Radeon busy"), gpu.measurement(idle_mib=20001):
                pass
            m.close.assert_called_once_with()
            with gpu.measurement(idle_mib=20000) as (guard, check):
                self.assertIs(guard, m)
                self.assertEqual(check, {"spare_mib":20000,"busy_pct":0})
            self.assertEqual(m.close.call_count, 2)

    def test_group_by_physical_engine(self):
        m=mock({'pid_42_luid_f_eng_1_engtype_3D':99,
                'pid_11_luid_f_eng_1_engtype_3D':2,
                'pid_10_luid_f_eng_1_engtype_3D':3,
                'pid_42_luid_f_eng_2_engtype_Compute 0':4.7})
        self.assertEqual(gpu.check_quiet(m,20000),dict(spare_mib=20000,busy_pct=5))
        with self.assertRaisesRegex(RuntimeError,'Radeon busy'):
            gpu.check_quiet(m,20001)
        m.summary(-1)['other_avg_pct']['pid_14_luid_f_eng_1_engtype_3D']=.1
        with self.assertRaisesRegex(RuntimeError,'Radeon busy'):
            gpu.check_quiet(m,20000)
        with self.assertRaisesRegex(RuntimeError,'Radeon busy'):
            gpu.check_quiet(mock({'pid_42_luid_f_eng_1_engtype_Compute 0':20}),0)

    def test_wait_for_recent_quiet_samples(self):
        m=mock(free=10000)
        m.rows=list(enumerate(range(12)))
        m.summary=Mock(side_effect=[m.summary(-1),mock(free=21000).summary(-1)])
        with patch.object(gpu.time,'sleep'):
            self.assertEqual(gpu.check_quiet(m,20000,wait=1),dict(spare_mib=21000,busy_pct=0))
        m.summary.assert_called_with(-1,3)

    def test_preflight_considers_idle_clients_before_starting_a_worker(self):
        m=mock(free=20000)
        held=dict(local={"pid_4_a":2<<30,"pid_4_b":2<<30})
        other=dict(local={"pid_4_a":2<<30,"pid_5_a":2<<30})
        m.rows=[(i,held) for i in range(9)]
        with self.assertRaisesRegex(RuntimeError,"other client"):
            gpu.check_quiet(m,19000,yield_mib=4096)
        self.assertEqual(gpu.check_quiet(m,19000)["spare_mib"],20000)
        m.summary=Mock(return_value=m.summary(-1))
        def release(_):
            m.rows.extend((i,other) for i in range(9,18))
        with patch.object(gpu.time,"sleep",side_effect=release):
            self.assertEqual(gpu.check_quiet(m,19000,wait=1,yield_mib=4096)["busy_pct"],0)
        m.summary.assert_called_with(-1,9)

    def test_yield_only_after_sustained_competing_allocation(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        guard=gpu.MemoryGuard(proc,4096)
        def tick(t,pid,size=4096):
            row={'local':{'pid_31_luid_f':18<<30,'total':20<<30,
                          f'pid_{pid}_a':(size-1024)<<20,f'pid_{pid}_b':1024<<20}}
            guard.update(t,row)
        tick(0,22)
        tick(1,22,4095)
        tick(2,22)
        tick(3,23)
        tick(4,23)
        proc.terminate.assert_not_called()
        tick(5,23)
        tick(6,23)
        proc.terminate.assert_called_once_with()
        self.assertTrue(guard.interrupted)

    def test_optional_shared_memory_cutoff_only_measures_our_worker(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        mon=SimpleNamespace(guard=None)

        def tick(at,mib):
            # Large allocations belonging to a different PID and a global
            # PDH total must not count toward the worker's shared usage.
            row=dict(local={"pid_12_memory":20<<30},
                     shared={"pid_312_memory":8<<30,"total":20<<30,
                             "pid_31_a":(mib-24)<<20,"pid_31_b":24<<20})
            mon.guard.update(at,row)

        with self.assertRaisesRegex(RuntimeError,"worker's shared GPU memory"):
            with gpu.yield_when_busy(mon,0,shared_mib=1024) as attach:
                attach(proc)
                tick(0,1024)
                tick(1,1023)
                tick(5,1200)
                tick(6,1024)
                proc.terminate.assert_not_called()
                tick(7,1024)
                tick(8,1024)
        self.assertIsNone(mon.guard)
        proc.terminate.assert_called_once_with()
        with self.assertRaises(ValueError):
            with gpu.yield_when_busy(mon,4096,shared_mib=-1):
                self.fail("invalid limit")

    def test_guard_reserves_adapter_memory_across_clients(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        monitor=SimpleNamespace(guard=None,capacity=24<<30)
        def sample(t,spare):
            # Per-process reservations can double count shared resources.
            monitor.guard.update(t,dict(local={"pid_42_memory":24<<30},
                                 adapter={"card":monitor.capacity-(spare<<20)}))
        with self.assertRaisesRegex(RuntimeError,"GPU memory reserve"):
            with gpu.yield_when_busy(monitor,0,reserve_mib=1536) as attach:
                attach(proc)
                sample(0,1500)
                sample(1,1536)
                sample(2,1535)
                sample(3,512)
                proc.terminate.assert_not_called()
                sample(4,0)
        proc.terminate.assert_called_once_with()
        self.assertIsNone(monitor.guard)
        with self.assertRaisesRegex(ValueError,"smaller than GPU capacity"):
            with gpu.yield_when_busy(monitor,0,reserve_mib=24576):
                self.fail("invalid reserve")

    def test_background_guard_requires_sustained_other_engine_activity(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        monitor=SimpleNamespace(guard=None,desktop_pids={10})
        def sample(t,other):
            monitor.guard.update(t,dict(local={},engine={
                "pid_10_card_eng_0_engtype_3D":80,
                "pid_31_card_eng_0_engtype_3D":95,
                "pid_32_card_eng_0_engtype_3D":10,
                "pid_33_card_eng_0_engtype_3D":other,
                "pid_34_card_eng_1_engtype_Copy":19}))
        with self.assertRaisesRegex(RuntimeError,"sustained background GPU"):
            with gpu.yield_when_busy(monitor,0,busy_pct=20) as attach:
                attach(proc)
                sample(0,0)
                sample(2,0)
                sample(4,10)
                sample(5,9)
                sample(6,11)
                sample(7,12)
                proc.terminate.assert_not_called()
                sample(8,10)
        proc.terminate.assert_called_once_with()
        self.assertIsNone(monitor.guard)
        with self.assertRaises(ValueError):
            with gpu.yield_when_busy(monitor,0,busy_pct=101):
                self.fail("invalid utilization threshold")

    def test_shared_and_local_limit_timers_do_not_accumulate(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        guard=gpu.MemoryGuard(proc,4096,shared_mib=1024)
        for at in range(8):
            guard.update(at,dict(local={"pid_22_memory":(4096 if at%2 else 0)<<20},
                                 shared={"pid_31_memory":(0 if at%2 else 1024)<<20}))
        proc.terminate.assert_not_called()

    def test_monitor_detaches_and_rejects_interrupted_measurement(self):
        proc=Mock(pid=31)
        proc.poll.return_value=None
        mon=SimpleNamespace(guard=None)
        with self.assertRaisesRegex(RuntimeError,'Benchmark interrupted'):
            with gpu.yield_when_busy(mon,4096) as attach:
                attach(proc)
                with self.assertRaisesRegex(RuntimeError,'Multiple'):
                    attach(Mock(pid=22))
                for t in (0,3):
                    mon.guard.update(t,{'local':{'pid_22_memory':4096<<20}})
        proc.terminate.assert_called_once_with()
        self.assertIsNone(mon.guard)
        with self.assertRaisesRegex(ValueError,'dedicated'):
            with gpu.yield_when_busy(None,4096):
                self.fail('missing monitor')
        with gpu.yield_when_busy(None,0) as attach:
            self.assertIsNone(attach)
        with self.assertRaisesRegex(RuntimeError,'previous error'):
            with gpu.yield_when_busy(mon,4096) as attach:
                attach(Mock(pid=30))
                raise RuntimeError('previous error')
        self.assertIsNone(mon.guard)

    def test_finished_process_is_left_alone(self):
        proc=Mock(pid=31)
        proc.poll.return_value=0
        guard=gpu.MemoryGuard(proc,4096)
        for t in (0,3):
            guard.update(t,{'local':{'pid_13_x':5<<30}})
        proc.terminate.assert_not_called()
        self.assertFalse(guard.interrupted)

    def test_snapshots_share_storage_without_changing_history(self):
        m=object.__new__(gpu.Monitor)
        m.rows=[]
        m._names={}
        m.luid="gpu"
        counters={"local":{"pid_12_GPU":75,"pid_0_gpu":0,"pid_12_other":60},
                  "shared":{"pid_12_gpu":0}, "adapter":{"GPU":0},
                  "engine":{"pid_12_GPU_0":0.01,"pid_24_GPU_0":4.2}}
        # Mimic PDH returning fresh key objects for every query.
        m.pdh=SimpleNamespace(paths=counters,values=lambda field:{
            name.encode().decode():value for name,value in counters[field].items()})
        first=m._sample()
        self.assertEqual(first,dict(local={"pid_12_GPU":75},shared={},adapter={"GPU":0},
                                    engine={"pid_24_GPU_0":4.2}))
        m.rows.append((0,first))
        self.assertIs(m._sample()["local"],first["local"])
        counters["local"]["pid_12_GPU"]=88
        counters["shared"]["pid_12_gpu"]=20
        second=m._sample()
        self.assertIsNot(first["local"],second["local"])
        self.assertIs(next(iter(first["local"])),next(iter(second["local"])))
        self.assertEqual((first["local"]["pid_12_GPU"],second["local"]["pid_12_GPU"]),(75,88))
        self.assertEqual(first["shared"],{})
        self.assertEqual(second["shared"],{"pid_12_gpu":20})
        counters["adapter"]["GPU_second"]=1
        with self.assertRaisesRegex(RuntimeError,"one GPU"):
            m._sample()

    def test_queue_counters_only_cover_the_timed_worker(self):
        import perigee_archive as audit
        m=object.__new__(gpu.Monitor)
        m.failure=m.guard=None
        m.close=Mock()
        m.capacity=24000<<20
        m.desktop_pids={42}
        def activity(pid,used,pct):
            return dict(adapter={'gpu':used<<20}, local={f'pid_{pid}_gpu':used<<20},
                        shared={f'pid_{pid}_gpu':64<<20},engine={'pid_66_luid_1_3D':pct})
        m.rows=[(1,activity(31,120,80)),(2,activity(31,18000,11)),
                (3,activity(31,18000,3)),(4,activity(12,900,98))]
        args=SimpleNamespace(telemetry=True,idle_mib=20000,idle_wait=0,yield_mib=4096)
        with patch.object(gpu,'Monitor',return_value=m), patch.object(gpu.time,'perf_counter',return_value=2), \
             patch.object(gpu,'check_quiet',return_value=dict(spare_mib=22000,busy_pct=2)):
            with gpu.queue_measurement(args) as (start,peaks):
                start(Mock(pid=31))
                self.assertEqual(m.guard.proc.pid,31)
                with self.assertRaisesRegex(RuntimeError,'Multiple workers'):
                    start(Mock(pid=32))
        self.assertIsNone(m.guard)
        m.close.assert_called_once()
        self.assertEqual(peaks,dict(gpu_samples=2,peak_dedicated_mib=18000,peak_shared_mib=64,
                                    peak_adapter_mib=18000,other_engine_pct=7,
                                    before_spare_mib=22000,before_other_pct=2))
        audit.check_queue_gpu(vars(args),peaks)
        for change in (dict(peak_shared_mib=-1),dict(other_engine_pct='NaN'),dict(gpu_samples=0),
                       dict(before_spare_mib=19600),dict(before_other_pct=6)):
            with self.assertRaises(ValueError):
                audit.check_queue_gpu(vars(args),peaks | change)
        del peaks['other_engine_pct']
        with self.assertRaises(ValueError):
            audit.check_queue_gpu(vars(args),peaks)

    def test_queue_counters_opt_in(self):
        from argparse import ArgumentParser
        p=ArgumentParser()
        gpu.queue_flags(p)
        a=p.parse_args([])
        gpu.queue_options(p,a)
        with patch.object(gpu,'Monitor') as mon, gpu.queue_measurement(a) as pair:
            self.assertEqual(pair,(None,{}))
        mon.assert_not_called()
        for key in ('--yield-mib','--idle-mib','--reserve-mib','--stop-busy-pct'):
            a=p.parse_args([key,'20'])
            gpu.queue_options(p,a)
            self.assertTrue(a.telemetry)

    def test_queue_pipe_callback_and_input(self):
        import subprocess
        import sys
        proc=[]
        cmd=[sys.executable,'-c','import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])']
        result=gpu.run_child(cmd,input=b'abc',stdout=subprocess.PIPE,timeout=15,on_start=proc.append)
        self.assertEqual((result.returncode,result.stdout),(0,b'cba'))
        self.assertEqual(len(proc),1)
        self.assertEqual(proc[0].poll(),0)
        with self.assertRaises(subprocess.CalledProcessError) as e:
            gpu.run_child([sys.executable,"-c","raise SystemExit(7)"],check=True,timeout=15,on_start=proc.append)
        self.assertEqual(e.exception.returncode,7)
        self.assertEqual(proc[1].poll(),7)

    def test_failed_monitor(self):
        m=mock()
        m.rows=[]
        with self.assertRaisesRegex(RuntimeError,'enough samples'):
            gpu.check_quiet(m,19000,timeout=0)
        m.failure=OSError('PDH unavailable')
        with self.assertRaisesRegex(OSError,'PDH unavailable'):
            gpu.check_quiet(m,19000)
