from typing import Any

import nest_asyncio
import streamlit as st

from frontend.st_utils import get_backend_api_client, initialize_st_page

nest_asyncio.apply()

initialize_st_page(title="Credentials", icon="🔑")

# Page content
client = get_backend_api_client()
NUM_COLUMNS = 4

ROTATING_KEY_CONNECTORS = {
    "wazirx": ("wazirx_api_key", "wazirx_api_secret", 5),
}


def render_rotating_keys(connector_name: str, key_field: str, secret_field: str, max_keys: int):
    """One row per key/secret pair. Returns (joined keys, joined secrets, errors)."""
    st.markdown("**API keys**")
    st.caption(f"Add up to {max_keys} keys from the same account. Requests rotate across them; "
               "a key the exchange rejects is taken out of rotation.")
    count = st.number_input("Number of API keys", min_value=1, max_value=max_keys, step=1, value=1,
                            key=f"{connector_name}_key_count")
    keys, secrets = [], []
    for i in range(int(count)):
        c_key, c_secret = st.columns(2)
        with c_key:
            keys.append(st.text_input(f"API key {i + 1}", type="password",
                                      key=f"{connector_name}_{key_field}_{i}").strip())
        with c_secret:
            secrets.append(st.text_input(f"API secret {i + 1}", type="password",
                                         key=f"{connector_name}_{secret_field}_{i}").strip())

    errors = []
    if not all(keys + secrets):
        errors.append("Every API key needs its secret, and neither can be blank.")
    if any("," in value for value in keys + secrets):
        errors.append("Enter one key or secret per box, without commas.")
    filled = [key for key in keys if key]
    if len(set(filled)) != len(filled):
        errors.append("Each API key can be entered only once.")
    return ",".join(keys), ",".join(secrets), errors


def get_all_connectors_config_map():
    # Get fresh client instance inside cached function
    connectors = client.connectors.list_connectors()
    config_map_dict = {}
    for connector_name in connectors:   # type: ignore
        try:
            config_map = client.connectors.get_config_map(connector_name=connector_name)
            config_map_dict[connector_name] = config_map
        except Exception as e:
            st.warning(f"Could not get config map for {connector_name}: {e}")
            config_map_dict[connector_name] = []
    return config_map_dict


def render_credential_row(account_name: str, credential_details: dict[str, Any]):
    connector_name = credential_details.get("connector_name", "")
    credential_type = credential_details.get("credential_type", "Master") 
    alias = credential_details.get("alias") 
    parameters = credential_details.get("parameters") or {}
    parameter_items = list(parameters.items())

    columns_spec = [2, 2, *([3] * max(len(parameter_items), 1)), 1]

    row_key = f"{account_name}_{connector_name}_{alias or 'master'}"

    with st.container(border=True):
        if credential_details.get("error"):
            st.error(f"`{connector_name}.yml` could not be loaded, and a bot using this account will "
                     f"fail to start until it is fixed or deleted: {credential_details['error']}")
        cols = st.columns(columns_spec, vertical_alignment="bottom")

        with cols[0]:
            st.text_input(
                "Connector",
                value=connector_name,
                disabled=True,
                key=f"{row_key}_connector",
            )

        with cols[1]:
            type_display = alias if alias else credential_type
            st.text_input(
                "Account Type",
                value=type_display,
                disabled=True,
                key=f"{row_key}_type",
            )

        rotating_fields = ROTATING_KEY_CONNECTORS.get(connector_name, ())[:2]
        if parameter_items:
            for index, (parameter_name, parameter_value) in enumerate(parameter_items, start=2):
                label = parameter_name.replace("_", " ").title()
                value = str(parameter_value) if parameter_value is not None else ""
                if parameter_name in rotating_fields and "," in value:
                    parts = [part.strip() for part in value.split(",")]
                    label = f"{label} ({len(parts)})"
                    value = ", ".join(parts)
                with cols[index]:
                    st.text_input(
                        label,
                        value=value,
                        disabled=True,
                        key=f"{row_key}_{parameter_name}",
                        help=value if parameter_name in rotating_fields else None,
                    )
        else:
            with cols[2]:
                st.text_input(
                    "Parameters",
                    value="No parameters",
                    disabled=True,
                    key=f"{row_key}_parameters",
                )

        with cols[-1]:
            st.write("")
            if st.button("🗑️", key=f"delete_credential_{row_key}"):
                client.accounts.delete_credential(account_name, connector_name, alias=alias)
                st.rerun()


all_connector_config_map = get_all_connectors_config_map()

# Get fresh accounts list
accounts = client.accounts.list_accounts()


# Section to add credentials
@st.fragment
def add_credentials_section():
    st.header("Add Credentials")
    c1, c2 = st.columns([1, 1])
    with c1:
        account_name = st.text_input("Account")
        if account_name and account_name not in accounts:
            st.write("Account does not exists, will create a new one")
    with c2:
        all_connectors = list(all_connector_config_map.keys())
        coindcx_index = all_connectors.index("coindcx") if "coindcx" in all_connectors else None
        connector_name = st.selectbox("Select Connector", options=all_connectors, index=coindcx_index)
        config_map = all_connector_config_map.get(connector_name, [])

    credential_type = st.radio(
        "Credential Type",
        ["Master", "Sub-account"],
        horizontal=True,
        key=f"{connector_name}_credential_type",
    )
    alias = None
    if credential_type == "Sub-account":
        alias = st.text_input(
            "Alias",
            placeholder=f"{connector_name}_sub_1",
            help="Custom storage name for this sub-account credential (e.g. 'binance_sub_1234'). Must be unique per connector.",
            key=f"{connector_name}_alias",
        )

    st.write(f"Provide details for {connector_name}:")
    config_inputs = {}
    key_errors = []

    rotating = ROTATING_KEY_CONNECTORS.get(connector_name)
    if rotating and rotating[0] in config_map and rotating[1] in config_map:
        key_field, secret_field, max_keys = rotating
        config_inputs[key_field], config_inputs[secret_field], key_errors = render_rotating_keys(
            connector_name, key_field, secret_field, max_keys)
        other_fields = [config for config in config_map if config not in (key_field, secret_field)]
        if other_fields:
            st.markdown("**Other settings**")
    else:
        other_fields = list(config_map)

    cols = st.columns(NUM_COLUMNS)
    for i, config in enumerate(other_fields):
        with cols[i % (NUM_COLUMNS - 1)]:
            config_inputs[config] = st.text_input(config, type="password", key=f"{connector_name}_{config}")

    with cols[-1]:
        if st.button("Submit Credentials"):
            if credential_type == "Sub-account" and not alias:
                st.error("Please provide an alias for the sub-account credential.")
            elif key_errors:
                for error in key_errors:
                    st.error(error)
            else:
                if account_name not in accounts:  # type: ignore
                    client.accounts.add_account(account_name)
                response = client.accounts.add_credential(account_name, connector_name, config_inputs, alias=alias)
                st.write(response)
                st.rerun()


add_credentials_section()

st.markdown("---")


@st.fragment
def accounts_section():
    st.header("Existing Credentials")
    if not accounts:
        st.write("No accounts available.")
        return
    for account in accounts:   # type: ignore
        col_title, col_btn, _ = st.columns([3, 1, 8])
        with col_title:
            st.markdown(f"#### 🏦 {account}")
        with col_btn:
            st.write("")  # vertical alignment nudge
            if st.button("🗑️", key=f"delete_{account}"):
                client.accounts.delete_account(account)
                st.rerun()
        try:
            account_credentials = client.accounts.get_account_credentials_details(account)
        except Exception as e:
            st.error(f"Failed to load credentials for {account}: {e}")
            st.markdown("---")
            continue
        if account_credentials:
            for credential_details in account_credentials:
                render_credential_row(account, credential_details)
        else:
            st.write("No credentials configured.")
        st.markdown("---")


accounts_section()
