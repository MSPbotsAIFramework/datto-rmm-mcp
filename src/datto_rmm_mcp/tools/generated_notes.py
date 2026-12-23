"""What each generated write tool changes and whether it can be undone (checked against the Datto RMM API v3.1.0 spec).

Appended to the tool description. NEVER_SERVED is empty: tools that return a secret are served like any other, switched off by default.
"""

NOTES = {
    "dattormm_create": "Creates a new site (and its optional proxy settings) in the account. Datto RMM has no API to delete a site, so this cannot be undone through this server; a repeated call may create a second site.",
    "dattormm_create_site_variable": "Adds a variable to one site; components running at that site can read it. Undo with dattormm_delete_site_variable. If masked is true the value is hidden afterwards.",
    "dattormm_create_account_variable": "Adds an account-wide variable that components on every site can read. Undo with dattormm_delete_account_variable. If masked is true the value is hidden afterwards.",
    "dattormm_move_device": "Moves a device to another site, so it follows that site's settings and policies and shows under it in reports. Recoverable: move it back with the same tool.",
    "dattormm_patch_now": "Starts the chosen Patch Management policy on the device right away; patches may be installed and the device may restart as the policy says. It cannot be cancelled from here.",
    "dattormm_update": "Overwrites the name, description, notes or flags of a site with the values sent; the old values are not kept, so read them first if they may be needed.",
    "dattormm_update_site_variable": "Overwrites the name and value of a site variable; the old value is not kept and cannot be read back if the variable is masked.",
    "dattormm_update_account_variable": "Overwrites the name and value of an account variable used by every site; the old value is not kept and cannot be read back if the variable is masked.",
    "dattormm_delete_site_variable": "Permanently deletes a site variable. Not recoverable: re-creating it needs the original value, and components that use it will no longer find it.",
    "dattormm_delete_account_variable": "Permanently deletes an account variable. Not recoverable: re-creating it needs the original value, and components on every site that use it will no longer find it.",
    "dattormm_update_proxy": "Creates or replaces the proxy settings of a site; devices there use the new proxy, so wrong settings can cut them off from Datto RMM. The old settings are not kept and the proxy password is never returned.",
    "dattormm_delete_proxy": "Removes the proxy settings of a site; devices there connect directly afterwards. Recoverable only by entering the settings again (the old password cannot be read back). Datto answers 204 if there were none.",
    "dattormm_set_warranty_data": "Overwrites the warranty date of one device (yyyy-mm-dd; null clears it); the old date is not kept.",
    "dattormm_set_udf_fields_1": "Sets user defined fields of one device. A field sent empty or null is deleted; fields not sent keep their value. Old values are not kept.",
    "dattormm_reset_api_keys": "Replaces the API key and secret of the calling user; the old pair stops working at once, including the one this connection uses. Cannot be undone.",
}
# Creates only add something; they are neither destructive nor safe to repeat.
ADDITIVE = frozenset({"dattormm_create", "dattormm_create_site_variable", "dattormm_create_account_variable"})
NOT_IDEMPOTENT = frozenset({"dattormm_patch_now"})
# Returns a new API key and secret in plain text; only this tool's answer carries them (never logged, never in errors).
PLAIN_SECRET_TOOLS = frozenset({"dattormm_reset_api_keys"})
NEVER_SERVED = frozenset()
MASKED = ("masked", "value")
WRITE_KWARGS = {"empty_200_unknown": True}


def describe(op):
    if op["name"] == "dattormm_reset_api_keys":
        return ("Returns a password / secret in plain text: the new API access key and secret key of the calling user. "
                "Resets them, so the old pair stops working at once, including the one this connection uses.")
    return op["summary"]


# POST updates that replace stored values (the old ones are not kept).
OVERWRITES = frozenset({
    "dattormm_update", "dattormm_update_proxy", "dattormm_set_udf_fields_1", "dattormm_set_warranty_data",
    "dattormm_update_site_variable", "dattormm_update_account_variable",
})
# A site create answered without the new site's uid is no confirmation.
ACK_ID = frozenset({"dattormm_create"})
ACK_KEY = "uid"
