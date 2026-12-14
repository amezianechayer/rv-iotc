from pathlib import Path
import sys, unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"models"))
from iotc_models import IOTC, CreditPipeline, LockedCache, Contract

class WindowTests(unittest.TestCase):
    def test_defect_e(self):
        io = IOTC(CreditPipeline())
        c = Contract(1,0,0,{"min_throughput":(1,11)},rate=(1,11))
        cid, reason = io.request(c)
        self.assertEqual(reason,"THROUGHPUT")
        # Independent check of monitoring for the inherited over-admission.
        c.granted = dict(c.want)
        c.state = "ACTIVE"
        io.run(1000,1,{"rate":1})
        self.assertEqual(c.observed["min_throughput"],(0,11))
        self.assertEqual(c.observed["first_missed_window"],(253,264))
        self.assertEqual(c.state,"VIOLATED")
    def test_boundaries_and_offered_demand(self):
        for backend in [CreditPipeline(),LockedCache()]:
            for cycles,rate,complete in [(39,1,False),(40,1,True),(40,0,False),(81,0,False)]:
                io = IOTC(backend)
                c = Contract(1,0,0,{"min_throughput":(1,40)},rate=(1,40))
                cid, reason = io.request(c)
                self.assertEqual(reason,"")
                io.activate(cid)
                io.run(cycles,1,{"rate":rate})
                self.assertEqual(c.observed["min_throughput"] is not None,complete)
                self.assertEqual(c.state,"ACTIVE")
    def test_two_classes(self):
        for seed in range(10):
            io=IOTC(CreditPipeline())
            for dom in range(2):
                cid,reason=io.request(Contract(dom,0,0,{"min_throughput":(2,56)}))
                self.assertEqual(reason,"")
                io.activate(cid)
            for c in io.run(1000,seed,{"rate":1}):
                self.assertGreaterEqual(c.observed["min_throughput"][0],2)
                self.assertEqual(c.state,"ACTIVE")

if __name__=="__main__":
    unittest.main(verbosity=2)
