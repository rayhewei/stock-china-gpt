import csv
import json
from pathlib import Path
import tempfile
import unittest

import qualified_report
from ticker_names import build_names,load_names


class Names(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))
        self.root = Path(temp)/'V1'
        self.root.mkdir()

    def test_packaged_names(self):
        names = load_names(Path(__file__).parent)
        for code,name in [('SH688577','浙海德曼'),('SZ002491','通鼎互联'),
                          ('SZ002642','荣联科技'),('BJ920505','九菱科技')]:
            self.assertEqual(names[code],name)

    def test_build_from_short_names_not_other_categories(self):
        (self.root.parent/'StockTicker.txt').write_text('SH600000\nSZ000001\n')
        data = [dict(code='600000',category='A股',zwjc='浦发银行'),
                dict(code='000001',category='A股',zwjc='平安银行'),
                dict(code='000001',category='指数',zwjc='上证指数')]
        path = self.root/'cninfo.json'
        path.write_text(json.dumps(data))
        self.assertEqual(build_names(self.root,path),{'SH600000':'浦发银行','SZ000001':'平安银行'})
        data.append(dict(code='000001',category='A股',zwjc='另一个名称'))
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            build_names(self.root,path)

    def test_missing_invalid_or_ambiguous_labels(self):
        self.assertEqual(load_names(self.root),{})
        path = self.root/'ticker_names.csv'
        path.write_text('code,name_cn\nSZ000001,平安银行\nSZ000001,其他银行\nSH600000,=计算()\n'
                        'BJ920000,*ST样本\n',encoding='utf-8-sig')
        self.assertEqual(load_names(self.root),{'BJ920000':'*ST样本'})
        path.write_bytes(b'\xff\xfe')
        self.assertEqual(load_names(self.root),{})

    def test_archive_has_names_and_independent_method_totals(self):
        folder = self.root/'state'/'daily_screen'
        day = '2026-12-29'
        (self.root/'ticker_names.csv').write_text('code,name_cn\nSZ002642,荣联科技\n',encoding='utf8')
        a = dict(code='SZ002642',method='pullback',wins=3,n=3)
        b = dict(code='SZ002642',method='reversal',wins=5,n=5)
        c = dict(code='SH600000',method='breakout',wins=11,n=12)
        for h,rows,signals,prior in [(5,[a,b],[b],[a]),(10,[c],[],[])]:
            target = folder/str(h)
            target.mkdir(parents=True)
            (target/'2026-12-28.json').write_text(json.dumps(dict(qualified=prior)))
            current = dict(asof=day,horizon=h,qualified=rows,signals=signals)
            (target/(day+'.json')).write_text(json.dumps(current))
            if h==5:
                self.assertIsNone(qualified_report.archived(self.root,day))
        report = qualified_report.archived(self.root,day)
        with report.open(encoding='utf-8-sig',newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([r['Chinese name (中文简称)'] for r in rows],['荣联科技','荣联科技',''])
        self.assertEqual([r['Triggered at close'] for r in rows],['no','yes','no'])
        self.assertEqual([r['New vs previous close for target'] for r in rows],['no','no','yes'])
        self.assertEqual([r['Historical wins'] for r in rows],['3','5','11'])
        self.assertEqual([r['Trading sessions'] for r in rows],['5','5','10'])
        self.assertEqual(rows[2]['Ticker'],'SH600000')
        self.assertEqual(rows[2]['Historical precision'],'91.67%')
