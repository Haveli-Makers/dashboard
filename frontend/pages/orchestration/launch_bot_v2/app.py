import time

import pandas as pd
import streamlit as st

from frontend.st_utils import get_backend_api_client, initialize_st_page

initialize_st_page(icon="🙌", show_readme=False)

# Initialize backend client
backend_api_client = get_backend_api_client()

DRAWDOWN_QUOTE_OPTIONS = ["INR", "USDT"]


def get_controller_configs():
    """Get all controller configurations using the new API."""
    try:
        return backend_api_client.controllers.list_controller_configs()
    except Exception as e:
        st.error(f"Failed to fetch controller configs: {e}")
        return []


@st.cache_data(ttl=30, show_spinner=False)
def get_trading_accounts(credentials_profile: str) -> list[dict]:
    """
    Every credential of a profile, as the accounts a bot can trade from: coindcx (master),
    coindcx__org1, ajaib... Cached briefly so the selector does not call the API on every rerun.
    """
    accounts = []
    for details in backend_api_client.accounts.get_account_credentials_details(credentials_profile):
        if details.get("credential_type") == "Unreadable":
            continue 
        connector, alias = details["connector_name"], details.get("alias")
        accounts.append({
            "connector": connector,
            "account": alias,  
            "label": f"{connector}__{alias}" if alias else f"{connector} (master)",
        })
    return sorted(accounts, key=lambda a: (a["connector"], a["account"] is not None, a["account"] or ""))


def controller_connectors(config_data: dict) -> set[str]:
    """The connectors a controller config trades on (one, or two for the arbitrage controllers)."""
    connectors = {config_data.get("connector_name")}
    for pair_key in ("exchange_pair_1", "exchange_pair_2"):
        pair = config_data.get(pair_key)
        if isinstance(pair, dict):
            connectors.add(pair.get("connector_name"))
    connectors.update({config_data.get("exchange_a"), config_data.get("exchange_b")})
    return {c for c in connectors if c}


def filter_hummingbot_images(images):
    """Filter images to only show Havelimakers-related ones."""
    from CONFIG import IMAGE_FILTER_KEYWORD
    filtered_images = []

    for image in images:
        try:
            if image.startswith(f'{IMAGE_FILTER_KEYWORD}:'):
                filtered_images.append(image)
        except Exception:
            continue

    return filtered_images


def launch_new_bot(bot_name, image_name, credentials, trading_account, selected_controllers,
                   connectors_by_controller, max_global_drawdown, max_controller_drawdown):
    """Launch a new bot with the selected configuration."""
    if not bot_name:
        st.warning("You need to define the bot name.")
        return False
    if not image_name:
        st.warning("You need to select the havelimakers image.")
        return False
    if not trading_account:
        st.warning("You need to select the trading account.")
        return False
    if not selected_controllers:
        st.warning("You need to select the controllers configs. Please select at least one controller "
                   "config by clicking on the checkbox.")
        return False

    connector = trading_account["connector"]
    mismatched = [name for name in selected_controllers
                  if connector not in connectors_by_controller.get(name, set())]
    if mismatched:
        details = ", ".join(
            f"{name} ({' / '.join(sorted(connectors_by_controller.get(name, set()))) or 'no connector'})"
            for name in mismatched)
        st.error(f"Trading account {trading_account['label']} is for {connector}, but these controllers "
                 f"trade on another connector: {details}. Pick a {connector} config, or the account "
                 f"for that connector.")
        return False
    st.info(f"🚀 Launching new bot with name: {bot_name}, image: {image_name}")

    start_time_str = time.strftime("%Y%m%d-%H%M")
    full_bot_name = f"{bot_name}-{start_time_str}"

    try:
        # Use the new deploy_v2_controllers method
        deploy_config = {
            "instance_name": full_bot_name,
            "credentials_profile": credentials,
            "controllers_config": selected_controllers,
            "image": image_name,
        }

        # Add optional drawdown parameters if set.
        # These fields already represent amounts in the selected quote asset.
        if max_global_drawdown is not None and max_global_drawdown > 0:
            deploy_config["max_global_drawdown_quote"] = max_global_drawdown
        if max_controller_drawdown is not None and max_controller_drawdown > 0:
            deploy_config["max_controller_drawdown_quote"] = max_controller_drawdown
        if trading_account["account"]:
            deploy_config["connector_accounts"] = {connector: trading_account["account"]}

        backend_api_client.bot_orchestration.deploy_v2_controllers(**deploy_config)
        st.success(f"Successfully deployed bot: {full_bot_name} trading from {trading_account['label']}, "
                   f"with drawdown limits in {drawdown_quote}")
        time.sleep(3)
        return True

    except Exception as e:
        st.error(f"Failed to deploy bot: {e}")
        return False


# Page Header
st.title("🚀 Deploy Trading Bot")
st.subheader("Configure and deploy your automated trading strategy")

# Bot Configuration Section
with st.container(border=True):
    st.info("🤖 **Bot Configuration:** Set up your bot instance with basic configuration")

    # Create four columns for the configuration inputs
    col1, col2, col_account, col3 = st.columns(4)

    with col1:
        bot_name = st.text_input(
            "Instance Name",
            placeholder="Enter a unique name for your bot instance",
            key="bot_name_input"
        )

    with col2:
        try:
            available_credentials = backend_api_client.accounts.list_accounts()
            credentials = st.selectbox(
                "Credentials Profile",
                options=available_credentials,
                index=0,
                key="credentials_select"
            )
        except Exception as e:
            st.error(f"Failed to fetch credentials: {e}")
            credentials = st.text_input(
                "Credentials Profile",
                value="master_account",
                key="credentials_input"
            )

    with col_account:
        trading_accounts = []
        if credentials:
            try:
                trading_accounts = get_trading_accounts(credentials)
            except Exception as e:
                st.error(f"Failed to fetch the accounts of {credentials}: {e}")
        trading_account = st.selectbox(
            "Trading Account",
            options=trading_accounts,
            format_func=lambda a: a["label"],
            index=0 if trading_accounts else None,
            placeholder="No credentials in this profile",
            disabled=not trading_accounts,
            help="The account the bot trades from. It must be for the connector the selected "
                 "controllers use; a sub-account (coindcx__org1) trades that connector from the "
                 "sub-account's keys instead of master's.",
            key=f"trading_account_select_{credentials}",
        )

    with col3:
        try:
            all_images = backend_api_client.docker.get_available_images("")
            available_images = filter_hummingbot_images(all_images)

            image_name = st.selectbox(
                "Bot Image",
                options=available_images,
                index=0,
                key="image_select"
            )

            if not available_images:
                st.error("No images available")
            else:
                st.write(f"Selected Image: {image_name}")
        except Exception as e:
            st.error(f"Failed to fetch available images: {e}")
            image_name = st.text_input(
                "Bot Image",
                value="havelimakers:latest",
                key="image_input"
            )

# Risk Management Section
with st.container(border=True):
    st.warning("⚠️ **Risk Management:** Choose the quote asset and set maximum drawdown limits in that "
               "quote to protect your capital")

    col1, col2, col3 = st.columns([1, 3, 3])

    with col1:
        drawdown_quote = st.selectbox(
            "Drawdown Quote",
            options=DRAWDOWN_QUOTE_OPTIONS,
            index=DRAWDOWN_QUOTE_OPTIONS.index("INR"),
            help="Choose the quote asset used for the drawdown limits",
            key="drawdown_quote_select"
        )

    with col2:
        max_global_drawdown = st.number_input(
            f"Max Global Drawdown ({drawdown_quote})",
            min_value=0.0,
            value=0.0,
            step=100.0,
            format="%.2f",
            help=f"Maximum allowed drawdown across all controllers in {drawdown_quote}",
            key="global_drawdown_input"
        )

    with col3:
        max_controller_drawdown = st.number_input(
            f"Max Controller Drawdown ({drawdown_quote})",
            min_value=0.0,
            value=0.0,
            step=100.0,
            format="%.2f",
            help=f"Maximum allowed drawdown per controller in {drawdown_quote}",
            key="controller_drawdown_input"
        )

# Controllers Section
with st.container(border=True):
    st.success("🎛️ **Controller Selection:** Select the trading controllers you want to deploy with this bot instance")

    # Get controller configs
    all_controllers_config = get_controller_configs()

    # Prepare data for the table
    data = []
    connectors_by_controller: dict[str, set[str]] = {}
    for config in all_controllers_config:
        # Handle case where config might be a string instead of dict
        if isinstance(config, str):
            st.warning(f"Unexpected config format: {config}. Expected a dictionary.")
            continue

        # Handle both old and new config format
        config_name = config.get("id")
        if not config_name:
            # Skip configs without an ID
            st.warning(f"Config missing 'id' field: {config}")
            continue

        config_data = config.get("config", config)  # New format has config nested
        connectors_by_controller[config_name] = controller_connectors(config_data)

        connector_name = config_data.get("connector_name", "Unknown")
        trading_pair = config_data.get("trading_pair", "Unknown")
        pair_1, pair_2 = config_data.get("exchange_pair_1"), config_data.get("exchange_pair_2")
        if isinstance(pair_1, dict) and isinstance(pair_2, dict):
            connector_name = f"{pair_1.get('connector_name')} / {pair_2.get('connector_name')}"
            trading_pair = f"{pair_1.get('trading_pair')} / {pair_2.get('trading_pair')}"
        if config_data.get("exchange_a") and config_data.get("exchange_b"):
            connector_name = f"{config_data['exchange_a']} / {config_data['exchange_b']}"
            trading_pair = ", ".join(config_data.get("trading_pairs") or []) or "Unknown"
        total_amount_quote = float(config_data.get("total_amount_quote", 0))

        # Extract controller info
        controller_name = config_data.get("controller_name", config_name)
        controller_type = config_data.get("controller_type", "generic")

        # Fix config base and version splitting
        config_parts = config_name.split("_")
        if len(config_parts) > 1:
            version = config_parts[-1]
            config_base = "_".join(config_parts[:-1])
        else:
            config_base = config_name
            version = "NaN"

        data.append({
            "Select": False,  # Checkbox column
            "Config Base": config_base,
            "Version": version,
            "Controller Name": controller_name,
            "Controller Type": controller_type,
            "Connector": connector_name,
            "Trading Pair": trading_pair,
            "Amount ": f"{total_amount_quote:,.2f}",
            "_config_name": config_name  # Hidden column for reference
        })

    # Display info and action buttons
    if data:
        # Create DataFrame
        df = pd.DataFrame(data)

        # Use data_editor with checkbox column for selection
        edited_df = st.data_editor(
            df,
            column_config={
                "Select": st.column_config.CheckboxColumn(
                    "Select",
                    help="Select controllers to deploy",
                    default=False,
                ),
                "_config_name": None,  # Hide this column
            },
            disabled=[col for col in df.columns if col != "Select"],  # Only allow editing the Select column
            hide_index=True,
            use_container_width=True,
            key="controller_table"
        )

        # Get selected controllers from the edited dataframe
        selected_controllers = [
            row["_config_name"]
            for _, row in edited_df.iterrows()
            if row["Select"]
        ]

        # Display selected count
        if selected_controllers:
            st.success(f"✅ {len(selected_controllers)} controller(s) selected for deployment")

        # Display action buttons
        st.divider()
        deploy_button_style = "primary" if selected_controllers else "secondary"
        if st.button("🚀 Deploy Bot", type=deploy_button_style, use_container_width=True):
            if selected_controllers:
                with st.spinner('🚀 Starting Bot... This process may take a few seconds'):
                    st.info(f"🚀 Launching new bot with name: {bot_name}, image: {image_name}")
                    if launch_new_bot(bot_name, image_name, credentials, trading_account,
                                      selected_controllers, connectors_by_controller,
                                      max_global_drawdown, max_controller_drawdown):
                        st.rerun()
            else:
                st.warning("Please select at least one controller to deploy")

    else:
        st.warning("⚠️ No controller configurations available. Please create some configurations first.")
