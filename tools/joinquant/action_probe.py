# Historical corporate action probe
from jqdata import *


def initialize(context):
    set_option('use_real_price', True)
    set_option('avoid_future_data', True)
    log.set_level('order', 'error')
    g.events = [
        ('300372.XSHE', '06-01', '06-02'),
        ('300061.XSHE', '06-02', '06-03'),
        ('002629.XSHE', '06-03', '06-04'),
        ('002105.XSHE', '06-09', '06-10'),
        ('002680.XSHE', '06-16', '06-17'),
        ('300327.XSHE', '06-23', '06-24'),
        ('002723.XSHE', '06-25', '06-26'),
        ('002352.XSHE', '07-15', '07-16'),
    ]
    run_daily(probe, time='09:35')


def probe(context):
    pf = context.portfolio
    quotes = get_current_data()
    for code, record, ex in g.events:
        day = str(context.current_dt.date())
        if day not in ('2015-' + record, '2015-' + ex):
            continue
        pos = pf.positions.get(code)
        held = pos.total_amount if pos else 0
        free = pos.closeable_amount if pos else 0
        cost = pos.avg_cost if pos else 0
        cash = pf.available_cash
        quote = quotes[code]
        result = None
        if day == '2015-' + record:
            result = order(code, 100)
        elif held:
            result = order_target(code, 0)
        log.info('ACTION %s %s held=%s free=%s cost=%s cash=%s quote=%s filled=%s after=%s' %
                 (day, code, held, free, cost, cash, quote.last_price,
                  result.filled if result else 0, pf.available_cash))
