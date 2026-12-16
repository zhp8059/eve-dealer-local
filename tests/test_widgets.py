import unittest
from desktop.widgets import ordered,typed

class Sorting(unittest.TestCase):
    def test_values(self):
        for a,b in [("-10","0"),("1,000","2万"),("900K","2M"),("2M ISK","1B"),("5%","20%"),("10","无限")]:
            self.assertLess(typed(a),typed(b))

    def test_missing(self):
        data=[("1","2"),("1","10"),("—","100"),("0","3")]
        read=lambda i,k:data[i][k]
        self.assertEqual(ordered(range(4),[(0,False),(1,True)],read),[3,1,0,2])
        self.assertEqual(ordered(range(4),[(0,True)],read),[0,1,3,2])
