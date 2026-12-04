"""Cold-swap drill: continue from the reconciled B anchor and honor the original C decision."""
from pathlib import Path

from exhibit import encode
from show.runtime import Exhibition
from tests.cold_transport import make_spare_root
from tests.workflow import Workflow, _view


def _scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    if expected != actual or downstream_expected != downstream_actual:
        raise AssertionError(f'{case_id}: expected {expected}, {downstream_expected}, '
                             f'got {actual}, {downstream_actual}')
    print('POINTWISE_SCENARIO ' + encode({'case_id': case_id, 'input': inputs, 'expected': expected,
          'actual': actual, 'downstream_expected': downstream_expected,
          'downstream_actual': downstream_actual, 'code_paths': paths, 'oracle': oracle}))


def main():
    with Workflow() as app:
        app.open([11, 12, 14, 17])
        app.pulse(11)
        app.stage_pair('B')
        app.select()
        aired = app.pulse(12)['delivery']
        app.receive(aired['right']['report'])
        app.receive(aired['left']['report'])
        anchor_review = app.lookup('/reviews', 12)
        app.stage_pair('C', 17)
        receipt_c = app.select('C', 17, 'r17')
        if receipt_c['status'] != 'confirmed':
            raise AssertionError('The C selection must be confirmed before the swap')

        app.stack.stop('left')
        spare_root = make_spare_root(app.root, Path(app.root) / 'spare-left-spare')
        spare = Exhibition(spare_root)
        try:
            spare_port = spare.start('left', screen_id='left-spare')
            app.stack.spare_ports['left-spare'] = spare_port
            record = app.desk('POST', '/replacements', {'request': 'swap-L', 'session': 'S',
                                                        'side': 'left', 'anchor': 12,
                                                        'screen': 'left-spare'})
            continued = app.pulse(14)
            left14 = continued['delivery']['left']
            old_report = {'session': 'S', 'beat': 14, 'side': 'left',
                          'origin': app.origin('B', 'left')}
            refused = app.receive(old_report, status=409)
            app.receive(left14['report'])
            app.receive(continued['delivery']['right']['report'])
            review14 = app.lookup('/reviews', 14)
            _scenario('cold.continue_from_reconciled_anchor',
                      {'anchor': 12, 'anchor_proof': anchor_review['proof'], 'swap': record},
                      {'status': 'active', 'first_beat': 14, 'screen': 'left-spare'},
                      {'status': record['status'], 'first_beat': record['first_beat'],
                       'screen': left14['report']['screen']},
                      {'old_left_report': 'wrong_instance', 'review14': 'reconciled p-B'},
                      {'old_left_report': refused['error']['code'],
                       'review14': f"{review14['status']} {review14['proof']}"},
                      ['show/replacement.py', 'screen/takeover.py', 'screen/output.py',
                       'review/reports.py'],
                      '基点第 12 拍已核齐 p-B，替补左屏从该拍实显续接第 14 拍，'
                      '旧屏同页回报不得占据接替拍位置。')

            honored = app.pulse(17)
            app.receive(honored['delivery']['left']['report'])
            app.receive(honored['delivery']['right']['report'])
            review17 = app.lookup('/reviews', 17)
            _scenario('cold.honor_original_decision',
                      {'beat': 17, 'receipt': receipt_c['request']},
                      {'decision': receipt_c['decision'], 'proof': 'p-C'},
                      {'decision': honored['pulse']['decision'], 'proof': review17['proof']},
                      {'anchor_review': 'unchanged', 'receipt': 'unchanged',
                       'left_origin': 'C', 'pixels_equal_B': True},
                      {'anchor_review': 'unchanged' if app.lookup('/reviews', 12) == anchor_review
                       else 'changed',
                       'receipt': 'unchanged' if app.receipt('r17') == receipt_c else 'changed',
                       'left_origin': honored['delivery']['left']['actual']['origin']['revision'],
                       'pixels_equal_B': honored['delivery']['left']['actual']['pixels']
                       == continued['delivery']['left']['actual']['pixels']},
                      ['show/commitment.py', 'show/replacement.py', 'screen/readiness.py',
                       'review/reconcile.py'],
                      '第 17 拍按换机前确认的原决定实显 C，B 与 C 像素相同须核对出处，'
                      '基点复盘与原回执保持不变。')
            print(encode({'anchor_review': anchor_review, 'replacement': record,
                          'continued': {side: _view(continued['delivery'][side]['actual'])
                                        for side in ('left', 'right')},
                          'left_report_screen': left14['report']['screen'],
                          'honored': {side: _view(honored['delivery'][side]['actual'])
                                      for side in ('left', 'right')},
                          'review14': review14, 'review17': review17,
                          'receipt_c': app.receipt('r17')}))
        finally:
            spare.close()


if __name__ == '__main__':
    main()
