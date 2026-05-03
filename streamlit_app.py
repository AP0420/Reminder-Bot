import streamlit as st
import pandas as pd
import time
import random
import threading
import os
import re
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings('ignore')

# Page configuration
st.set_page_config(
    page_title="WhatsApp Session Reminder Bot",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for better UI
st.markdown("""
<style>
    .stButton button {
        width: 100%;
        border-radius: 10px;
        font-weight: 500;
    }
    .success-toast {
        background-color: #28a745;
        color: white;
        padding: 10px;
        border-radius: 5px;
        margin: 10px 0;
    }
    .warning-toast {
        background-color: #ffc107;
        color: #333;
        padding: 10px;
        border-radius: 5px;
        margin: 10px 0;
    }
    .error-toast {
        background-color: #dc3545;
        color: white;
        padding: 10px;
        border-radius: 5px;
        margin: 10px 0;
    }
    .info-box {
        background-color: #e7f3ff;
        border-left: 4px solid #2196f3;
        padding: 12px;
        border-radius: 8px;
        margin: 10px 0;
    }
    .stat-card {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 20px;
        border-radius: 15px;
        color: white;
        text-align: center;
    }
    .log-entry {
        font-family: monospace;
        font-size: 12px;
        padding: 4px;
        border-bottom: 1px solid #eee;
    }
</style>
""", unsafe_allow_html=True)

# Initialize session state
if 'bot_running' not in st.session_state:
    st.session_state.bot_running = False
if 'bot_paused' not in st.session_state:
    st.session_state.bot_paused = False
if 'sessions' not in st.session_state:
    st.session_state.sessions = []
if 'sent_reminders' not in st.session_state:
    st.session_state.sent_reminders = set()
if 'logs' not in st.session_state:
    st.session_state.logs = []
if 'driver' not in st.session_state:
    st.session_state.driver = None
if 'stop_flag' not in st.session_state:
    st.session_state.stop_flag = False
if 'bot_thread' not in st.session_state:
    st.session_state.bot_thread = None
if 'raw_sheet_data' not in st.session_state:
    st.session_state.raw_sheet_data = None
if 'stats' not in st.session_state:
    st.session_state.stats = {'total': 0, 'sent': 0, 'failed': 0, 'remaining': 0}

# Default Google Sheet URL
DEFAULT_SHEET_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vSS2CmVDFGwgUMjsFBxN7BZfCuDOKRM0NJBsUkjxzP7Iq7fHqnfsl5MJNo3c66L6HiU-XEgz4bhNKPq/pub?gid=0&single=true&output=csv"

# ─── LOGGING ─────────────────────────────
def add_log(message, level='info'):
    entry = {
        'time': datetime.now().strftime('%H:%M:%S'),
        'message': message,
        'level': level,
    }
    st.session_state.logs.append(entry)
    # Keep only last 200 logs
    if len(st.session_state.logs) > 200:
        st.session_state.logs = st.session_state.logs[-200:]

# ─── TIME PARSER ─────────────────────────
def parse_time_val(time_val):
    try:
        if hasattr(time_val, 'hour'):
            return time_val
        time_str = str(time_val).strip()
        if not time_str or time_str.lower() == 'nan':
            return None
        try:
            time_float = float(time_str)
            if 0 <= time_float < 1:
                hours = int(time_float * 24)
                minutes = int((time_float * 24 * 60) % 60)
                return datetime.strptime(f"{hours:02d}:{minutes:02d}", "%H:%M").time()
        except:
            pass
        for fmt in ['%H:%M:%S', '%H:%M', '%I:%M %p', '%I:%M%p']:
            try:
                return datetime.strptime(time_str, fmt).time()
            except:
                continue
        return None
    except:
        return None

# ─── LOAD GOOGLE SHEET ───────────────────
def load_sessions(sheet_url):
    """Load sessions from Google Sheet CSV."""
    try:
        df = pd.read_csv(sheet_url)
        
        # Store raw data for preview
        st.session_state.raw_sheet_data = {
            'columns': df.columns.tolist(),
            'data': df.head(20).fillna('').to_dict(orient='records'),
            'total_rows': len(df),
            'last_updated': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
        
        add_log(f"✅ Loaded {len(df)} rows from Google Sheet", 'success')
    except Exception as e:
        add_log(f"❌ Failed to load Google Sheet: {e}", 'error')
        return []

    # Filter for today only
    today = datetime.now().date()
    if 'Date' in df.columns:
        df['Date_parsed'] = pd.to_datetime(df['Date'], errors='coerce').dt.date
        today_df = df[df['Date_parsed'] == today].copy()
        
        if len(today_df) == 0:
            add_log(f"⚠️ No sessions for today ({today}). Loading all sessions.", 'warning')
            today_df = df.copy()
        else:
            add_log(f"📅 Found {len(today_df)} sessions for today ({today})", 'success')
    else:
        today_df = df.copy()
        add_log("⚠️ No 'Date' column found, using all data", 'warning')

    # Parse times
    if 'Time Start' in today_df.columns and 'Time End' in today_df.columns:
        today_df['Time Start_parsed'] = today_df['Time Start'].apply(parse_time_val)
        today_df['Time End_parsed'] = today_df['Time End'].apply(parse_time_val)
        today_df = today_df[today_df['Time Start_parsed'].notna() & today_df['Time End_parsed'].notna()].copy()
    
    if 'Host Name' in today_df.columns:
        today_df = today_df.dropna(subset=['Host Name'])
    if 'Subject' in today_df.columns:
        today_df = today_df.dropna(subset=['Subject'])

    sessions = []
    for idx, row in today_df.iterrows():
        s = row.get('Time Start_parsed')
        e = row.get('Time End_parsed')
        
        if s is None or e is None:
            continue
            
        fmt_s = s.strftime('%I:%M %p').lstrip('0') if s else ''
        fmt_e = e.strftime('%I:%M %p').lstrip('0') if e else ''

        # Get Zoom credentials if available
        zoom_id = row.get('Trainer Meeting ID', '')
        if pd.notna(zoom_id) and zoom_id:
            zoom_id_clean = str(zoom_id).replace('@digivarsity.in', '').strip()
            zoom_id_full = f"{zoom_id_clean}@digivarsity.in"
        else:
            zoom_id_full = 'Not provided'

        password = row.get('Trainer Meeting Password', '')
        password_clean = str(password).strip() if pd.notna(password) and password else 'Not provided'

        feedback = row.get('Feedback Link', '')
        feedback_clean = str(feedback).strip() if pd.notna(feedback) and str(feedback).strip() else ''

        session_id = f"{s.strftime('%H%M')}_{str(row.get('Host Name', ''))[:20]}"

        sessions.append({
            'id': session_id,
            'start_time': s.strftime('%H:%M:%S'),
            'end_time': e.strftime('%H:%M:%S'),
            'formatted_start': fmt_s,
            'formatted_end': fmt_e,
            'subject': str(row.get('Subject', 'N/A')),
            'host': str(row.get('Host Name', 'N/A')),
            'faculty': str(row.get('Faculty Name', 'Not specified')) if pd.notna(row.get('Faculty Name', '')) else 'Not specified',
            'zoom_id': zoom_id_full,
            'password': password_clean,
            'university': str(row.get('University', 'N/A')),
            'program': str(row.get('Program', 'N/A')),
            'batch': str(row.get('Batch', 'N/A')),
            'semester': str(row.get('Semester', 'N/A')),
            'feedback_link': feedback_clean,
            'status': 'pending',
        })

    sessions.sort(key=lambda x: x['start_time'])
    add_log(f"📋 Prepared {len(sessions)} valid sessions", 'success')
    return sessions

# ─── WHATSAPP HELPERS ────────────────────
def type_like_human(element, text, min_delay=0.05, max_delay=0.15):
    for char in text:
        element.send_keys(char)
        time.sleep(random.uniform(min_delay, max_delay))

def wait_for_element(driver, by, value, timeout=10):
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    try:
        return WebDriverWait(driver, timeout).until(EC.presence_of_element_located((by, value)))
    except Exception:
        return None

def find_search_box(driver):
    from selenium.webdriver.common.by import By
    selectors = [
        ('css', 'input[data-tab="3"]'),
        ('css', 'input[role="textbox"]'),
        ('css', 'input[aria-label="Search or start a new chat"]'),
        ('xpath', '//input[@placeholder="Search or start a new chat"]'),
        ('xpath', '//div[@data-tab="3"]//input'),
    ]
    for method, sel in selectors:
        try:
            by = By.CSS_SELECTOR if method == 'css' else By.XPATH
            el = wait_for_element(driver, by, sel, timeout=4)
            if el:
                return el
        except Exception:
            pass
    return None

def search_and_open_group(driver, group_name):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys

    add_log(f"🔍 Searching for group: {group_name}", 'info')
    time.sleep(2)
    search_box = find_search_box(driver)
    if not search_box:
        add_log("❌ Could not find WhatsApp search box", 'error')
        return False

    search_box.click()
    time.sleep(0.5)
    try:
        search_box.clear()
    except Exception:
        search_box.send_keys(Keys.CONTROL + 'a')
        search_box.send_keys(Keys.BACKSPACE)
    time.sleep(0.5)

    type_like_human(search_box, group_name)
    time.sleep(2.5)

    for method_name, by, sel in [
        ('title', By.XPATH, f'//span[@title="{group_name}"]'),
        ('listitem', By.XPATH, f'//div[@role="listitem"]'),
        ('keyboard', None, None),
    ]:
        try:
            if method_name == 'keyboard':
                search_box.send_keys(Keys.ARROW_DOWN)
                time.sleep(0.8)
                search_box.send_keys(Keys.ENTER)
                time.sleep(2)
            elif method_name == 'listitem':
                items = driver.find_elements(by, sel)
                for item in items:
                    if group_name in item.text:
                        item.click()
                        time.sleep(2)
                        break
                else:
                    continue
            else:
                el = wait_for_element(driver, by, sel, timeout=3)
                if el:
                    el.click()
                    time.sleep(2)

            msg_box = wait_for_element(driver, By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]', timeout=3)
            if msg_box:
                add_log(f"✅ Opened group: {group_name}", 'success')
                return True
        except Exception:
            pass

    add_log(f"❌ Failed to open group: {group_name}", 'error')
    return False

def send_reminder(driver, group_name, session):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys

    host_name = session['host']
    add_log(f"📨 Sending reminder for {host_name} - {session['subject'][:30]}", 'info')

    for attempt in range(2):
        try:
            if not search_and_open_group(driver, group_name):
                continue
            time.sleep(2)

            msg_box = wait_for_element(driver, By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]', timeout=5)
            if not msg_box:
                add_log("⚠️ Message box not found", 'warning')
                continue

            msg_box.click()
            time.sleep(0.8)
            try:
                msg_box.send_keys(Keys.CONTROL + 'a')
                time.sleep(0.3)
                msg_box.send_keys(Keys.BACKSPACE)
            except Exception:
                pass

            # Handle multiple hosts
            host_parts = re.split(r'\s*[&,]\s*|\s+and\s+', host_name)
            individual_hosts = [p.strip() for p in host_parts if p.strip()]
            if not individual_hosts:
                individual_hosts = [host_name]

            for i, single_host in enumerate(individual_hosts):
                msg_box.send_keys('@')
                time.sleep(0.7)
                type_like_human(msg_box, single_host, min_delay=0.12, max_delay=0.25)
                time.sleep(2.5)
                msg_box.send_keys(Keys.ENTER)
                time.sleep(1.2)
                if i < len(individual_hosts) - 1:
                    msg_box.send_keys(', ')
                    time.sleep(0.5)

            msg_box.send_keys(Keys.SHIFT + Keys.ENTER)
            time.sleep(0.4)

            feedback_line = f"*Feedback Link:* {session['feedback_link']}" if session['feedback_link'] else "*Feedback Link:* Not provided"

            message = '\n'.join([
                '*📚 Session Details*',
                '',
                f"*University:* {session['university']}",
                f"*Time:* {session['formatted_start']} - {session['formatted_end']}",
                f"*Subject:* {session['subject']}",
                f"*Faculty:* {session['faculty']}",
                '',
                '*🔑 Zoom Credentials*',
                f"*Meeting ID:* {session['zoom_id']}",
                f"*Password:* {session['password']}",
                '',
                feedback_line,
                '',
                'Please be on time! ⏰',
            ])

            type_like_human(msg_box, message, min_delay=0.02, max_delay=0.05)
            time.sleep(0.8)
            msg_box.send_keys(Keys.ENTER)
            add_log(f"✅ Reminder sent to @{host_name}", 'success')
            return True

        except Exception as e:
            add_log(f"⚠️ Attempt {attempt+1} failed: {str(e)[:80]}", 'warning')
            time.sleep(5)

    add_log(f"❌ Failed to send reminder for {host_name}", 'error')
    return False

def send_simple_message(driver, group_name, message):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    try:
        if not search_and_open_group(driver, group_name):
            return False
        msg_box = wait_for_element(driver, By.XPATH, '//div[@contenteditable="true"][@data-tab="10"]', timeout=5)
        if not msg_box:
            return False
        msg_box.click()
        time.sleep(0.8)
        type_like_human(msg_box, message, min_delay=0.04, max_delay=0.1)
        time.sleep(0.5)
        msg_box.send_keys(Keys.ENTER)
        return True
    except Exception as e:
        add_log(f"❌ Error sending message: {e}", 'error')
        return False

# ─── BOT LOOP ────────────────────────────
def bot_run(sheet_url, group_name, reminder_mins, check_interval):
    add_log('🤖 Bot started!', 'success')

    try:
        from selenium import webdriver
        from selenium.webdriver.firefox.options import Options

        options = Options()
        
        # Try to use existing profile if available
        profile_path = st.session_state.get('firefox_profile', '')
        if profile_path and os.path.exists(profile_path):
            options.profile = profile_path
            add_log(f"📁 Using Firefox profile: {profile_path}", 'info')
        
        driver = webdriver.Firefox(options=options)
        st.session_state.driver = driver
        driver.get('https://web.whatsapp.com')
        add_log('🌐 WhatsApp Web opened! Please scan QR code if needed', 'info')
        
        # Wait for WhatsApp to load
        for i in range(60):
            if st.session_state.stop_flag:
                driver.quit()
                st.session_state.bot_running = False
                return
            time.sleep(1)
            try:
                sb = find_search_box(driver)
                if sb:
                    add_log('✅ WhatsApp Web loaded successfully!', 'success')
                    break
            except Exception:
                pass
        else:
            add_log('⚠️ WhatsApp may not be fully loaded – continuing anyway', 'warning')

    except Exception as e:
        add_log(f'❌ Failed to start Firefox: {e}', 'error')
        st.session_state.bot_running = False
        return

    # Load initial sessions
    sessions = load_sessions(sheet_url)
    if not sessions:
        add_log('❌ No sessions found!', 'error')
        st.session_state.bot_running = False
        return
    
    st.session_state.sessions = sessions
    st.session_state.stats['total'] = len(sessions)
    st.session_state.stats['remaining'] = len(sessions)
    sent_reminders = st.session_state.sent_reminders

    # Determine stop time
    if sessions:
        last_time_str = sessions[-1]['end_time']
        last_dt = datetime.combine(datetime.now().date(), datetime.strptime(last_time_str, '%H:%M:%S').time())
        stop_dt = last_dt + timedelta(minutes=30)
    else:
        stop_dt = datetime.now() + timedelta(hours=8)

    add_log(f"⏰ Bot will run until {stop_dt.strftime('%I:%M %p')}", 'info')

    try:
        while datetime.now() < stop_dt and not st.session_state.stop_flag:
            if st.session_state.bot_paused:
                time.sleep(5)
                continue

            now = datetime.now()
            
            # Check for reminders
            needs_reminder = []
            for session in sessions:
                sid = session['id']
                if sid in sent_reminders:
                    continue
                start_t = datetime.strptime(session['start_time'], '%H:%M:%S').time()
                start_dt = datetime.combine(now.date(), start_t)
                mins_until = (start_dt - now).total_seconds() / 60
                window_low = reminder_mins - 5
                window_high = reminder_mins + 5
                if window_low <= mins_until <= window_high:
                    needs_reminder.append(session)

            if needs_reminder:
                add_log(f"🔔 {len(needs_reminder)} reminder(s) to send", 'info')
                for session in needs_reminder:
                    if send_reminder(driver, group_name, session):
                        sent_reminders.add(session['id'])
                        session['status'] = 'sent'
                        st.session_state.stats['sent'] += 1
                    else:
                        session['status'] = 'failed'
                        st.session_state.stats['failed'] += 1
                    st.session_state.stats['remaining'] = st.session_state.stats['total'] - len(sent_reminders)
                    time.sleep(5)

            # Sleep for check interval
            for _ in range(check_interval * 60):
                if st.session_state.stop_flag or st.session_state.bot_paused:
                    break
                time.sleep(1)

    except Exception as e:
        add_log(f'❌ Bot error: {e}', 'error')

    finally:
        # Send daily report
        add_log('📊 Sending daily report…', 'info')
        try:
            total = st.session_state.stats['total']
            sent = st.session_state.stats['sent']
            failed = st.session_state.stats['failed']
            missed = total - sent - failed
            report = f"""📊 DAILY SESSION REPORT

Date: {datetime.now().strftime('%d %b %Y')}
Total sessions: {total}
Reminders sent: {sent}
Failed: {failed}
Missed: {missed}

✅ All done! Thank you everyone! 🙏"""
            send_simple_message(driver, group_name, report)
        except Exception as e:
            add_log(f"⚠️ Could not send daily report: {e}", 'warning')

        try:
            driver.quit()
        except Exception:
            pass

        st.session_state.bot_running = False
        st.session_state.driver = None
        add_log('🏁 Bot finished!', 'success')

# ─── MAIN UI ─────────────────────────────
def main():
    st.title("🤖 WhatsApp Session Reminder Bot")
    st.markdown("Automated session reminders for faculty and hosts | Powered by Google Sheets")
    
    # Sidebar for configuration
    with st.sidebar:
        st.header("⚙️ Configuration")
        
        sheet_url = st.text_input(
            "Google Sheet CSV URL",
            value=DEFAULT_SHEET_URL,
            help="Get the 'publish as CSV' link from your Google Sheet"
        )
        
        group_name = st.text_input(
            "WhatsApp Group Name",
            value="Session Hosting",
            help="Exact name of your WhatsApp group"
        )
        
        reminder_minutes = st.number_input(
            "Reminder Minutes Before Session",
            min_value=5,
            max_value=120,
            value=30,
            step=5
        )
        
        check_interval = st.number_input(
            "Check Interval (minutes)",
            min_value=1,
            max_value=10,
            value=2
        )
        
        firefox_profile = st.text_input(
            "Firefox Profile Path (optional)",
            placeholder="C:/Users/.../Profiles/xxxx.default",
            help="For persistent WhatsApp login"
        )
        st.session_state.firefox_profile = firefox_profile
        
        st.divider()
        
        # Control buttons
        st.header("🎮 Controls")
        
        col1, col2 = st.columns(2)
        with col1:
            if st.button("▶️ Start Bot", use_container_width=True, disabled=st.session_state.bot_running):
                if not st.session_state.bot_running:
                    st.session_state.bot_running = True
                    st.session_state.bot_paused = False
                    st.session_state.stop_flag = False
                    st.session_state.sent_reminders = set()
                    st.session_state.stats = {'total': 0, 'sent': 0, 'failed': 0, 'remaining': 0}
                    st.session_state.logs = []
                    
                    # Start bot in background thread
                    thread = threading.Thread(
                        target=bot_run,
                        args=(sheet_url, group_name, reminder_minutes, check_interval),
                        daemon=True
                    )
                    thread.start()
                    st.session_state.bot_thread = thread
                    st.rerun()
        
        with col2:
            if st.button("⏹️ Stop Bot", use_container_width=True, disabled=not st.session_state.bot_running):
                st.session_state.stop_flag = True
                st.session_state.bot_running = False
                st.rerun()
        
        col3, col4 = st.columns(2)
        with col3:
            if st.button("⏸️ Pause/Resume", use_container_width=True, disabled=not st.session_state.bot_running):
                st.session_state.bot_paused = not st.session_state.bot_paused
                status = "paused" if st.session_state.bot_paused else "resumed"
                add_log(f"Bot {status}", 'warning')
                st.rerun()
        
        with col4:
            if st.button("🔄 Reset", use_container_width=True):
                st.session_state.bot_running = False
                st.session_state.stop_flag = True
                st.session_state.bot_paused = False
                st.session_state.sessions = []
                st.session_state.sent_reminders = set()
                st.session_state.logs = []
                st.session_state.stats = {'total': 0, 'sent': 0, 'failed': 0, 'remaining': 0}
                if st.session_state.driver:
                    try:
                        st.session_state.driver.quit()
                    except:
                        pass
                st.session_state.driver = None
                add_log("🔄 Bot reset complete!", 'success')
                st.rerun()
        
        # Refresh sheet button
        if st.button("🔄 Refresh Sheet", use_container_width=True):
            with st.spinner("Loading sheet..."):
                sessions = load_sessions(sheet_url)
                if sessions:
                    st.session_state.sessions = sessions
                    st.session_state.stats['total'] = len(sessions)
                    st.session_state.stats['remaining'] = len(sessions)
                    st.success(f"Loaded {len(sessions)} sessions!")
                    st.rerun()
    
    # Main content area
    # Status indicators
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        status_color = "🟢" if st.session_state.bot_running and not st.session_state.bot_paused else "🟡" if st.session_state.bot_paused else "🔴"
        st.metric("Bot Status", f"{status_color} {'Running' if st.session_state.bot_running else 'Stopped'}")
    with col2:
        st.metric("Total Sessions", st.session_state.stats['total'])
    with col3:
        st.metric("Reminders Sent", st.session_state.stats['sent'])
    with col4:
        st.metric("Remaining", st.session_state.stats['remaining'])
    
    # Tabs for different views
    tab1, tab2, tab3 = st.tabs(["📊 Today's Sessions", "📄 Google Sheet Preview", "📝 Live Logs"])
    
    with tab1:
        if st.session_state.sessions:
            # Convert sessions to DataFrame for display
            df_display = pd.DataFrame(st.session_state.sessions)
            display_cols = ['formatted_start', 'formatted_end', 'subject', 'host', 'faculty', 'university', 'status']
            st.dataframe(
                df_display[display_cols],
                use_container_width=True,
                column_config={
                    "formatted_start": "Start",
                    "formatted_end": "End",
                    "status": st.column_config.Column(
                        "Status",
                        width="small",
                    )
                }
            )
        else:
            st.info("No sessions loaded. Click 'Refresh Sheet' to load data.")
    
    with tab2:
        if st.session_state.raw_sheet_data and st.session_state.raw_sheet_data.get('data'):
            st.caption(f"Last updated: {st.session_state.raw_sheet_data.get('last_updated', 'N/A')}")
            st.caption(f"Total rows: {st.session_state.raw_sheet_data.get('total_rows', 0)}")
            df_raw = pd.DataFrame(st.session_state.raw_sheet_data['data'])
            st.dataframe(df_raw, use_container_width=True)
        else:
            st.info("Click 'Refresh Sheet' to load Google Sheet data")
    
    with tab3:
        log_container = st.container(height=400)
        with log_container:
            for log in reversed(st.session_state.logs[-100:]):  # Show last 100 logs
                icon = "ℹ️" if log['level'] == 'info' else "✅" if log['level'] == 'success' else "⚠️" if log['level'] == 'warning' else "❌"
                st.markdown(f"`[{log['time']}]` {icon} {log['message']}")
    
    # Auto-refresh every 2 seconds
    if st.session_state.bot_running:
        time.sleep(1)
        st.rerun()

if __name__ == "__main__":
    main()