import streamlit as st


def main_page():
    return [st.Page("frontend/pages/landing.py", title="Dashboard", icon="📊", url_path="landing")]


def public_pages():
    return {
        "Data": [
            st.Page(
                "frontend/pages/data/download_candles/app.py",
                title="Download Candles",
                icon="💹",
                url_path="download_candles"
            ),
            st.Page(
                "frontend/pages/data/download_spread/app.py",
                title="Download Spread",
                icon="📊",
                url_path="download_spread"
            ),
        ],
        # "Community Pages": [
        #     st.Page("frontend/pages/data/tvl_vs_mcap/app.py", title="TVL vs Market Cap", icon="🦉", url_path="tvl_vs_mcap"),
        # ]
    }


def filter_sections(pages, visible_sections=None):
    if visible_sections is None:
        return pages
    filtered = {k: v for k, v in pages.items() if k in visible_sections}
    return filtered or {"Main": main_page()}


def private_pages():
    return {
        "Accounts": [
            st.Page(
                "frontend/pages/orchestration/credentials/app.py",
                title="Credentials",
                icon="🔑",
                url_path="creds"
            ),
            # st.Page(
            #     "frontend/pages/orchestration/portfolio/app.py",
            #     title="Portfolio",
            #     icon="💰",
            #     url_path="portfolio"
            # ),
            st.Page(
                "frontend/pages/orchestration/trading/app.py",
                title="Trading",
                icon="🪄",
                url_path="trading"
            ),
        ],
        "Trading Bots": [
            st.Page(
                "frontend/pages/orchestration/config_generator.py",
                title="Config Generator",
                icon="🧩",
                url_path="config_generator"
            ),
            st.Page(
                "frontend/pages/orchestration/launch_bot_v2/app.py",
                title="Deploy V2",
                icon="🚀",
                url_path="launch_bot_v2"
            ),
            st.Page(
                "frontend/pages/orchestration/instances/app.py",
                title="Instances",
                icon="🦅",
                url_path="instances"
            ),
            # Bot Monitoring (bot health, orders per bot, PnL) is hidden for now; its code stays in
            # frontend/pages/orchestration/bot_monitoring/. Put its st.Page back here to show it again.
            st.Page(
                "frontend/pages/orchestration/account_monitoring/app.py",
                title="Account Monitoring",
                icon="🏦",
                url_path="account_monitoring"
            ),
            st.Page(
                "frontend/pages/orchestration/archived_bots/app.py",
                title="Archived Bots",
                icon="🗃️",
                url_path="archived_bots"
            ),
        ],
        "Scripts": [
            st.Page(
                "frontend/pages/scripts/app.py",
                title="Workflows",
                icon="📝",
                url_path="scripts"
            ),
        ],
    }
