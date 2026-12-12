import math
from firebase_functions import https_fn, scheduler_fn
from firebase_admin import initialize_app, firestore, auth as firebase_auth
import google.cloud.firestore
from firebase_functions.options import CorsOptions

app = initialize_app()

# Configure CORS
cors = CorsOptions(
    cors_origins=["*"],
    cors_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"]
)

def _plan_details(plan, reference):
    """Match Tophat's read order, without migrating documents while reading."""
    for key in ('details', 'formData'):
        value = plan.get(key)
        if isinstance(value, dict) and value:
            return value
    legacy = reference.collection('details').document('main').get()
    return legacy.to_dict() if legacy.exists else {}


def _merge_details(current, patch):
    merged = dict(current)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            value = _merge_details(merged[key], value)
        merged[key] = value
    return merged


# Generic Plan CRUD operations
# Commenting to test push

@https_fn.on_call()
def create_plan(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated to create a plan.')

    uid = req.auth.uid
    data = req.data

    if not isinstance(data, dict) or 'planName' not in data or 'planType' not in data:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='Invalid request data.')

    plan_data = {
        'planName': data.get('planName', 'Untitled Plan'),
        'planType': data['planType'],
        'formData': data.get('formData', {}),
        'membership': 'standalone',
        'createdAt': firestore.SERVER_TIMESTAMP,
        'lastUpdated': firestore.SERVER_TIMESTAMP
    }

    firestore_client: google.cloud.firestore.Client = firestore.client()

    try:
        doc_ref = firestore_client.collection(f'users/{uid}/plans').document()
        if 'details' in data:
            plan_data['details'] = data['details']
        doc_ref.set(plan_data)
        
        return {'success': True, 'message': 'Plan created successfully.', 'planId': doc_ref.id}
    except Exception as e:
        print(f"Error creating plan: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message='Error creating plan.')


@https_fn.on_call()
def read_plan(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated to read a plan.')

    uid = req.auth.uid
    data = req.data

    if not isinstance(data, dict) or 'planId' not in data:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='Invalid request data.')

    plan_id = data['planId']
    firestore_client: google.cloud.firestore.Client = firestore.client()

    try:
        doc_ref = firestore_client.collection(f'users/{uid}/plans').document(plan_id)
        doc = doc_ref.get()

        if not doc.exists:
            raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.NOT_FOUND,
                                      message='Plan not found.')

        plan_data = doc.to_dict()
        
        plan_data['details'] = _plan_details(plan_data, doc_ref)

        return {'success': True, 'plan': plan_data}
    except Exception as e:
        print(f"Error reading plan: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message='Error reading plan.')

@https_fn.on_call()
def update_plan(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated to update a plan.')

    uid = req.auth.uid
    data = req.data

    if not isinstance(data, dict) or 'planId' not in data or 'planName' not in data:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='Invalid request data.')

    plan_id = data['planId']
    plan_data = {
        'planName': data['planName'],
        'lastUpdated': firestore.SERVER_TIMESTAMP
    }

    firestore_client: google.cloud.firestore.Client = firestore.client()

    try:
        doc_ref = firestore_client.collection(f'users/{uid}/plans').document(plan_id)
        if 'details' in data:
            # Keep partial updates in the authoritative location for legacy callers.
            snapshot = doc_ref.get()
            if not snapshot.exists:
                return {'success': False, 'message': 'Plan not found.'}
            current = _plan_details(snapshot.to_dict(), doc_ref)
            plan_data['details'] = _merge_details(current, data['details'])
            # Reject the stale read if someone edited this plan during the merge.
            option = firestore_client.write_option(last_update_time=snapshot.update_time)
            doc_ref.update(plan_data, option=option)
        else:
            doc_ref.update(plan_data)

        return {'success': True, 'message': 'Plan updated successfully.'}
    except Exception as e:
        print(f"Error updating plan: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message='Error updating plan.')

@https_fn.on_call()
def delete_plan(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated to delete a plan.')

    uid = req.auth.uid
    data = req.data

    if not isinstance(data, dict) or 'planId' not in data:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='Invalid request data.')

    plan_id = data['planId']
    firestore_client: google.cloud.firestore.Client = firestore.client()

    try:
        doc_ref = firestore_client.collection(f'users/{uid}/plans').document(plan_id)
        # Delete plan-specific details subcollection
        details_ref = doc_ref.collection('details').document('main')
        details_ref.delete()
        # Delete main plan document
        doc_ref.delete()

        return {'success': True, 'message': 'Plan deleted successfully.'}
    except Exception as e:
        print(f"Error deleting plan: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message='Error deleting plan.')

@https_fn.on_call()
def list_plans(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated to list plans.')

    uid = req.auth.uid
    firestore_client: google.cloud.firestore.Client = firestore.client()

    try:
        plans = firestore_client.collection(f'users/{uid}/plans').stream()
        plans_list = []
        for plan in plans:
            plan_dict = plan.to_dict()
            last_updated = plan_dict.get('lastUpdated')
            # Convert Firestore timestamp to string timestamp if it exists
            if last_updated and hasattr(last_updated, 'isoformat'):
                last_updated = last_updated.isoformat()
            
            details_data = _plan_details(plan_dict, plan.reference)

            plans_list.append({
                'id': plan.id,
                'planName': plan_dict.get('planName'),
                'planType': plan_dict.get('planType'),
                'details': details_data,
                **{key: plan_dict[key] for key in ('membership', 'sourcePlanId') if key in plan_dict},
                'lastUpdated': last_updated
            })
        return {'success': True, 'plans': plans_list}
    except Exception as e:
        print(f"Error listing plans: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message='Error listing plans.')
import requests
import datetime
from firebase_functions import scheduler_fn

def fetch_yahoo_price(symbol):
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        headers = {'User-Agent': 'Mozilla/5.0'}
        res = requests.get(url, headers=headers, timeout=5)
        if res.status_code == 200:
            data = res.json()
            return data.get('chart', {}).get('result', [{}])[0].get('meta', {}).get('regularMarketPrice')
    except Exception as e:
        print(f"Error fetching price for {symbol}: {e}")
    return None

@https_fn.on_call()
def fetch_quote(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated.')
    data = req.data
    symbol = data.get('symbol')
    if not symbol:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='symbol is required.')
    
    price = fetch_yahoo_price(symbol)
    if price is None:
        return {'success': False, 'message': 'Failed to fetch price.'}
    
    return {'success': True, 'price': price}

def _take_snapshot_for_plan(uid, plan_id, plan_dict, details_data, firestore_client):
    if not details_data or not isinstance(details_data, dict):
        return False
    try:
        provenance = {}
        if plan_dict.get('planType') == 'rebalance' and details_data.get('assets'):
            updated_assets = []
            complete = True
            for original in details_data['assets']:
                asset = dict(original)
                kind = asset.get('type')
                if kind in ('equity', 'bond', 'crypto'):
                    symbol = (asset.get('symbol') or '').strip().upper()
                    if kind == 'crypto' and symbol and '-' not in symbol:
                        symbol += '-USD'
                    price = fetch_yahoo_price(symbol) if symbol else None
                    if type(price) in (int, float) and math.isfinite(price) and price > 0:
                        asset['price'] = price
                    else:
                        complete = False
                updated_assets.append(asset)
            details_data = {**details_data, 'assets': updated_assets}
            provenance['historySource'] = 'observed' if complete else 'unspecified'

        today_str = datetime.datetime.now().strftime('%Y-%m-%d')
        snapshot_ref = firestore_client.collection(f'users/{uid}/plans/{plan_id}/history').document(today_str)
        snapshot_ref.set({
            **provenance,
            'timestamp': firestore.SERVER_TIMESTAMP,
            'planType': plan_dict.get('planType'),
            'details': details_data
        })
        return True
    except Exception as e:
        print(f"Failed to snapshot plan {plan_id}: {e}")
        return False

@https_fn.on_call()
def take_snapshot(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated.')
    uid = req.auth.uid
    data = req.data
    plan_id = data.get('planId')
    if not plan_id:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='planId is required.')

    firestore_client = firestore.client()
    try:
        doc_ref = firestore_client.collection(f'users/{uid}/plans').document(plan_id)
        doc = doc_ref.get()
        if not doc.exists:
            return {'success': False, 'message': 'Plan not found.'}
        
        plan = doc.to_dict()
        details = _plan_details(plan, doc_ref)
        if not _take_snapshot_for_plan(uid, plan_id, plan, details, firestore_client):
            return {'success': False, 'message': 'Snapshot unavailable. Check plan details and retry.'}
        return {'success': True, 'message': 'Snapshot taken successfully.'}
    except Exception as e:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL,
                                  message=str(e))

@scheduler_fn.on_schedule(schedule="0 0 1 * *")
def monthly_snapshot(event: scheduler_fn.ScheduledEvent) -> None:
    firestore_client = firestore.client()
    # Client saves can create a subcollection without a parent user document.
    for plan in firestore_client.collection_group('plans').stream():
        parts = plan.reference.path.split('/')
        if len(parts) != 4 or parts[0] != 'users' or parts[2] != 'plans':
            continue
        try:
            data = plan.to_dict()
            if data.get('membership') == 'variant':
                continue
            details = _plan_details(data, plan.reference)
            _take_snapshot_for_plan(parts[1], plan.id, data, details, firestore_client)
        except Exception as e:
            print(f"Error processing plan {plan.id}: {e}")

@https_fn.on_call()
def fetch_historical_prices(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated.')
    data = req.data
    symbols = data.get('symbols', [])
    start_date = data.get('startDate')

    if not symbols or not start_date:
        return {'success': False, 'message': 'symbols and startDate are required.'}

    import yfinance as yf
    try:
        results = {}
        for symbol in symbols:
            ticker = yf.Ticker(symbol)
            hist = ticker.history(start=start_date, interval="1mo")
            for date, row in hist.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                if date_str not in results:
                    results[date_str] = {}
                results[date_str][symbol] = float(row['Close'])
        return {'success': True, 'prices': results}
    except Exception as e:
        print(f"Error fetching historical prices: {str(e)}")
        return {'success': False, 'message': str(e)}

@https_fn.on_call()
def fetch_option_chain(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated.')
    data = req.data
    symbol = data.get('symbol')
    if not symbol:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT,
                                  message='symbol is required.')
    
    import yfinance as yf
    import json
    try:
        ticker = yf.Ticker(symbol)
        expirations = ticker.options
        if not expirations:
            return {'success': False, 'message': 'No options found.'}
        
        # We'll just return the first 3 expirations and their puts
        results = []
        for exp in expirations[:3]:
            opt = ticker.option_chain(exp)
            # convert to json dicts, replace NaN with None
            puts = opt.puts.replace({float('nan'): None}).to_dict(orient='records')
            results.append({
                'expiration': exp,
                'puts': puts
            })
            
        return {'success': True, 'expirations': results, 'currentPrice': fetch_yahoo_price(symbol)}
    except Exception as e:
        print(f"Error fetching options for {symbol}: {e}")
        return {'success': False, 'message': str(e)}

# --- ADMIN & LICENSING FUNCTIONS ---

@https_fn.on_call()
def list_admin_users(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED,
                                  message='User must be authenticated.')
    
    # Check if caller has admin role custom claim or is in admin whitelist
    caller_role = req.auth.token.get('role')
    caller_email = req.auth.token.get('email', '')
    admin_emails = ['sentral@gmail.com', 'zeke@tophatfinancial.com']
    
    if caller_role != 'admin' and caller_email not in admin_emails:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.PERMISSION_DENIED,
                                  message='Administrative access required.')

    firestore_client = firestore.client()

    try:
        users_list = []
        page = firebase_auth.list_users()
        
        while page:
            for user in page.users:
                uid = user.uid
                email = user.email or 'No Email'
                custom_claims = user.custom_claims or {}
                user_role = custom_claims.get('role', 'free')
                
                # If email is in admin whitelist, force admin display
                if email in admin_emails:
                    user_role = 'admin'
                
                # Check user plan count in Firestore
                plans_count = 0
                try:
                    plans_stream = firestore_client.collection(f'users/{uid}/plans').stream()
                    plans_count = len(list(plans_stream))
                except Exception:
                    pass
                
                # Creation / last sign in dates
                creation_time = user.user_metadata.creation_timestamp
                last_sign_in = user.user_metadata.last_sign_in_timestamp
                
                from datetime import datetime
                joined_date = datetime.fromtimestamp(creation_time / 1000.0).strftime('%Y-%m-%d') if creation_time else 'Unknown'
                last_active = datetime.fromtimestamp(last_sign_in / 1000.0).strftime('%Y-%m-%d') if last_sign_in else 'Never'

                users_list.append({
                    'id': uid,
                    'email': email,
                    'role': user_role,
                    'joinedDate': joined_date,
                    'lastActive': last_active,
                    'plansCount': plans_count
                })
            
            page = page.get_next_page()

        return {'success': True, 'users': users_list}
    except Exception as e:
        print(f"Error listing admin users: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL, message=str(e))


@https_fn.on_call()
def update_user_role(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED, message='Unauthenticated.')
    
    caller_role = req.auth.token.get('role')
    caller_email = req.auth.token.get('email', '')
    admin_emails = ['sentral@gmail.com', 'zeke@tophatfinancial.com']
    
    if caller_role != 'admin' and caller_email not in admin_emails:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.PERMISSION_DENIED, message='Admin required.')

    data = req.data or {}
    target_uid = data.get('userId')
    new_role = data.get('role')

    if not target_uid or not new_role or new_role not in ['free', 'paid', 'admin']:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT, message='Invalid uid or role.')

    try:
        # Set custom claim in Firebase Auth
        firebase_auth.set_custom_user_claims(target_uid, {'role': new_role})
        
        # Also update user document in Firestore
        firestore_client = firestore.client()
        user_ref = firestore_client.collection('users').document(target_uid)
        user_ref.set({'role': new_role, 'lastUpdated': firestore.SERVER_TIMESTAMP}, merge=True)

        return {'success': True, 'message': f'Role for user {target_uid} updated to {new_role}.'}
    except Exception as e:
        print(f"Error updating user role: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL, message=str(e))


@https_fn.on_call()
def redeem_license_code(req: https_fn.CallableRequest) -> dict:
    if not req.auth:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.UNAUTHENTICATED, message='User must be signed in.')

    uid = req.auth.uid
    email = req.auth.token.get('email', '')
    data = req.data or {}
    raw_code = (data.get('code') or '').strip().upper()

    if not raw_code:
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INVALID_ARGUMENT, message='License code is required.')

    firestore_client = firestore.client()
    key_ref = firestore_client.collection('license_keys').document(raw_code)

    try:
        doc = key_ref.get()
        if not doc.exists:
            # Check demo / master promo keys
            if raw_code.startswith('TOPHAT-PRO') or raw_code.startswith('DECO-2026') or raw_code == 'TOPHAT-PRO-2026':
                role_to_grant = 'paid'
            else:
                return {'success': False, 'message': 'Invalid license or promo code.'}
        else:
            key_data = doc.to_dict() or {}
            if key_data.get('isUsed'):
                return {'success': False, 'message': 'This code has already been redeemed.'}
            role_to_grant = key_data.get('roleGranted', 'paid')

            # Mark key as used
            key_ref.update({
                'isUsed': True,
                'usedBy': uid,
                'usedByEmail': email,
                'usedAt': firestore.SERVER_TIMESTAMP
            })

        # Grant claim to user
        firebase_auth.set_custom_user_claims(uid, {'role': role_to_grant})

        # Update Firestore user document
        user_ref = firestore_client.collection('users').document(uid)
        user_ref.set({'role': role_to_grant, 'redeemedCode': raw_code, 'lastUpdated': firestore.SERVER_TIMESTAMP}, merge=True)

        return {
            'success': True, 
            'message': f'Congratulations! Code redeemed successfully. Pro features unlocked.', 
            'roleGranted': role_to_grant
        }
    except Exception as e:
        print(f"Error redeeming license code: {str(e)}")
        raise https_fn.HttpsError(code=https_fn.FunctionsErrorCode.INTERNAL, message=str(e))

