"""Prepared experiment and observed response counts. Never sends invitations."""
from datetime import datetime, timezone


def experiment(brief, slug, public_url, version):
    return {
        'status': 'prepared plan; no delivery action performed',
        'audience': brief['segment'], 'offer': brief['offer'], 'brand': 'Terra',
        'channel': brief['channel'], 'campaign_slug': slug, 'offer_version': version,
        'landing_url': public_url,
        'hypothesis': 'Some intended users will describe a concrete upcoming use and want to try the free beta.',
        'planned_sample': {'invited_people_target': 10, 'qualified_response_target': 3,
                           'label': 'Planning targets, not observed results'},
        'audience_criteria': [
            'Adult caver planning a permitted trip and keeping their own trip records',
            'Has a concrete use for saved public places, private notes, files or entrance sketches',
            'Outside the founding team; select intended users rather than convenience-only classmates',
        ],
        'qualification_rule': [
            'A real intended user, not an operator or demo submission',
            'A specific task supported by the current beta',
            'Explicit interest in trying it for an upcoming trip, supported by the response or a consented follow-up',
            'Record the evidence and reason before marking qualified; missing evidence stays an inquiry',
        ],
        'attribution': 'Use this campaign link for this channel only. Responses retain the published offer version seen.',
        'measurement': 'Count delivered invitations separately. Page requests are not people. Qualification is operator assessment, not payment.',
        'spending_limit_new_usd': 0,
        'execution': 'Only send after Ian authorizes exact recipients and channel. This export sends and publishes nothing.',
        'follow_up': 'Use the exported follow-up only after permission to contact; never treat silence as interest.',
        'decision': 'After ten delivered invitations and a 72-hour response window, compare actual qualified responses with the target; inspect failures before expanding.',
    }


def results(db, campaign_id, slug, version):
    counts = db.execute("""SELECT is_test,COUNT(*),SUM(status='qualified') FROM leads
                           WHERE campaign_id=? AND campaign_version=? GROUP BY is_test""", (campaign_id, version)).fetchall()
    groups = {bool(row[0]): {'responses': row[1], 'qualified': row[2]} for row in counts}
    empty = {'responses': 0, 'qualified': 0}
    visits = db.execute('SELECT COALESCE(SUM(requests),0) FROM campaign_visits WHERE campaign_id=?', (campaign_id,)).fetchone()[0]
    return {
        'observed_at_utc': datetime.now(timezone.utc).isoformat(),
        'source': 'Terra campaign response records; counts are submissions, not unique people',
        'campaign_slug': slug, 'offer_version': version,
        'real': groups.get(False, empty), 'test': groups.get(True, empty),
        'page_requests_all_versions': visits,
        'delivered_invitations': None, 'delivery_evidence': 'Not recorded by this system',
        'qualified_response_rate': None,
        'paid_ad_spend_usd': None, 'all_in_cost_usd': None,
        'limits': 'No delivery denominator or costs are inferred. Zero form responses does not establish zero off-platform contact. Test records are excluded from real counts. Qualified responses are not orders or revenue.',
    }
