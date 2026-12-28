"""Untidy tables for the tests, the same every time, together with the right answers calculated separately."""
from datetime import date, timedelta
import random

REGIONS, PRODUCTS = ('华东', '华南', '华北', '西南'), ('手机', '平板', '电脑', '耳机', '手表')
HEADER = ['订单编号', '日期', '地区', '产品', '客户编号', '数量', '单价', '销售额', '成本']
EPOCH = date(1899, 12, 30)


def sales(count=600, seed=7, dirty=True):
    """(rows as they stand on the sheet, the clean records behind them)."""
    rnd = random.Random(seed)
    price = dict(zip(PRODUCTS, (3200, 2100, 6500, 480, 1500)))
    rows, truth = [], []
    for i in range(count):
        day = date(2025, 1, 1) + timedelta(days=rnd.randrange(365))
        region, product = rnd.choices(REGIONS, (4, 3, 2, 1))[0], rnd.choices(PRODUCTS, (4, 2, 2, 5, 3))[0]
        amount = rnd.randint(1, 12)
        unit = round(price[product] * rnd.uniform(.9, 1.1), 2)
        sale = round(amount * unit, 2)
        cost = round(sale * rnd.uniform(.55, .8), 2)
        record = [f'DD{i + 1:05d}', (day - EPOCH).days, region, product, f'{rnd.randint(1, 60):04d}', amount, unit,
                  sale, cost]
        truth.append(record)
        shown = list(record)
        if dirty:
            if i % 41 == 3:
                shown[7] = f'￥{sale:,.2f}'
            if i % 53 == 5:
                shown[1] = day.strftime('%Y/%m/%d') if i % 2 else day.strftime('%Y年%m月%d日')
            if i % 37 == 7:
                shown[2] = f' {region} '
            if i % 61 == 9:
                shown[5] = str(amount)
        rows.append(shown)
        if dirty and i % 150 == 77:
            rows.append(list(shown))  # an exact double
        if dirty and i == 300:
            rows.append([None] * len(HEADER))
    return rows, truth


def by(truth, column, value=7):
    out = {}
    for r in truth:
        out[r[column]] = out.get(r[column], 0) + r[value]
    return out


CUSTOMERS = ([['客户编号', '客户名称', '等级', '所在城市']]
             + [[f'{i:04d}', f'客户{i:03d}有限公司', 'ABC'[i % 3], ('上海', '广州', '北京', '成都')[i % 4]] for i in range(1, 58)])
