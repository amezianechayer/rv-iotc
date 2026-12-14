"""Cross chunk boundaries using the same streams and cumulative observation times."""
import unittest
from copy import deepcopy
from iotc_models import Contract, CreditPipeline, IOTC, LockedCache

def setup(backend):
    m=IOTC(backend())
    for i,w in enumerate((33,35)):
        c=Contract(i,0,0,{"min_throughput":(1,w)},rate=(1,w))
        cid,err=m.request(c)
        assert err=="" and m.activate(cid)==""
    return m

class Continuous(unittest.TestCase):
    def test_partition(self):
        for backend in CreditPipeline,LockedCache:
            for seed in (1,9,38):
                env=dict(rate=.9, ports_per_class=2, sync_at={32:(0,True)},ops=[(32,'sync',0)])
                a,b,c=(setup(backend) for _ in range(3))
                reference=deepcopy([x.observed for x in a.run(700,seed,env)])
                b.advance(0,seed=seed,env=env)
                for n in (32,1,1,1,14,217,434):
                    b.advance(n)
                c.advance(700,seed=seed,env=env)
                self.assertEqual(reference,[x.observed for x in b.contracts.values()])
                self.assertEqual(b.contracts,c.contracts)
                self.assertEqual(b.elapsed,700)
    def test_partial(self):
        m=setup(LockedCache)
        self.assertIsNone(m.advance(32,env={"rate":1})[0].observed['min_throughput'])
        self.assertIsNotNone(m.advance(1)[0].observed['min_throughput'])
        with self.assertRaises(ValueError): m.advance(1,seed=1)
        m.clock_change(0)
        with self.assertRaises(ValueError): m.advance(1)
if __name__=="__main__": unittest.main(verbosity=2)
