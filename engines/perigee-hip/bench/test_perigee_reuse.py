"""Check single-token edits, repeated requests and the stale-answer detector."""
import unittest

import perigee_duel as duel
import perigee_reuse as reuse


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.fragments=[b" ",b" copper",b"-",b"426",b"7",b"-b",b"ir",b"ch",b".",
                        b"428",b"\n",b"\r\n",b" embedded",b" supplied"]
        self.ids=[0]*8192
        self.ids[2800:2808]=range(1,9)
        self.ids[-1500]=10
        self.ids[-13]=12

    def test_mutations(self):
        rows=list(reuse.workload(self.ids,self.fragments))
        self.assertEqual(len(rows),6)
        self.assertEqual(self.ids,rows[0][1])
        self.assertEqual(rows[0][1],rows[1][1])
        self.assertEqual(rows[4][1],rows[5][1])
        for i,pos in enumerate([8192-13,8192-1500,2802],start=2):
            different=[j for j,(x,y) in enumerate(zip(rows[i-1][1],rows[i][1])) if x!=y]
            self.assertEqual(different,[pos])
            joined=b"".join(self.fragments[v] for v in rows[i][1])
            self.assertIn(rows[i][2].encode(),joined)
        self.assertNotEqual(rows[-1][2],rows[0][2])

    def test_stale_answer(self):
        class Decoder:
            pieces=self.fragments
            def answer(self,tokens):
                return duel.NEEDLE
        def call(prompt,count,*,reuse,checkpoint):
            self.assertTrue(checkpoint)
            return duel.Output([23,200008],True,len(prompt)-int(reuse),int(reuse),10,9,0,0)
        rows=list(reuse.session(call,Decoder(),self.ids))
        self.assertEqual([r["grade"] for r in rows],["exact"]*4+["wrong"]*2)
        self.assertEqual(rows[4]["common"],2802)
        self.assertEqual(rows[1]["same_tokens"],1)
        self.assertEqual(rows[5]["kept"],0)


if __name__=="__main__":
    unittest.main()
