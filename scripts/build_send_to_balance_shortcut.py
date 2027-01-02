#!/usr/bin/env python3
"""Build the unsigned ``Send to Balance.shortcut`` recipe.

iOS 15+ refuses unsigned shortcut files. Signing needs a Mac signed into
iCloud (``shortcuts sign --mode anyone``) — not an Apple Developer account.
This script only writes the unsigned binary plist that ``scripts/sign_shortcut.sh``
(or the Mac's Shortcuts app after a manual rebuild) can sign.

What the shortcut does
----------------------
From the share sheet it accepts images, PDFs and generic files, then for each
one saves into the Shortcuts iCloud Documents folder at
``/Balance Inbox/<timestamp>-<original name>`` (Files: iCloud Drive →
Shortcuts → Balance Inbox — not ``com~apple~CloudDocs``)
with overwrite off, so two receipts never clobber each other.
"""

from __future__ import annotations

import argparse
import plistlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "shortcuts"
OBJ = "\ufffc"  # object-replacement character Shortcuts uses for attachments


def _uid(n: int) -> str:
    # Stable UUIDs so rebuilds are diff-friendly.
    return f"B100000{n:01d}-1111-4000-8000-00000000000{n:01d}".upper()


def token_string(parts: list) -> dict:
    chars: list[str] = []
    attachments: dict[str, dict] = {}
    pos = 0
    for part in parts:
        if isinstance(part, str):
            chars.append(part)
            pos += len(part)
        else:
            attachments[f"{{{pos}, 1}}"] = part
            chars.append(OBJ)
            pos += 1
    return {
        "WFSerializationType": "WFTextTokenString",
        "Value": {
            "attachmentsByRange": attachments,
            "string": "".join(chars),
        },
    }


def token_attachment(val: dict) -> dict:
    return {"WFSerializationType": "WFTextTokenAttachment", "Value": val}


def action_output(uid: str, name: str, aggrandizements=None) -> dict:
    d = {"Type": "ActionOutput", "OutputUUID": uid, "OutputName": name}
    if aggrandizements:
        d["Aggrandizements"] = aggrandizements
    return d


def var_ref(name: str, aggrandizements=None) -> dict:
    d = {"Type": "Variable", "VariableName": name}
    if aggrandizements:
        d["Aggrandizements"] = aggrandizements
    return d


def extension_input(aggrandizements=None) -> dict:
    d = {"Type": "ExtensionInput"}
    if aggrandizements:
        d["Aggrandizements"] = aggrandizements
    return d


def file_name_agg() -> dict:
    return {
        "Type": "WFPropertyVariableAggrandizement",
        "PropertyName": "Name",
    }


def build() -> dict:
    """Repeat with Each over share-sheet input → Save File into Balance Inbox."""
    g_each = "B2000001-2222-4000-8000-000000000001"
    u_date = _uid(1)
    u_fmt = _uid(2)
    u_name = _uid(3)
    u_save = _uid(4)
    u_each_end = _uid(5)
    u_notify = _uid(6)

    actions = [
        # Repeat with Each — Shortcut Input (share sheet files)
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_each,
                "WFControlFlowMode": 0,
                "WFInput": token_attachment(extension_input()),
            },
        },
        # Current Date
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.date",
            "WFWorkflowActionParameters": {
                "UUID": u_date,
                "WFDateActionMode": "Current Date",
            },
        },
        # Format as yyyyMMdd-HHmmss for a unique prefix
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.format.date",
            "WFWorkflowActionParameters": {
                "UUID": u_fmt,
                "WFDate": token_string([action_output(u_date, "Date")]),
                "WFDateFormatStyle": "Custom",
                "WFDateFormat": "yyyyMMdd-HHmmss",
            },
        },
        # Get Name of Repeat Item (falls back gracefully for nameless images)
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.getitemname",
            "WFWorkflowActionParameters": {
                "UUID": u_name,
                "WFInput": token_attachment(var_ref("Repeat Item")),
            },
        },
        # Save File → iCloud Drive /Balance Inbox/<stamp>-<name>
        # Ask Where = false, Overwrite = false.
        #
        # Important: WFFileStorageService "iCloud Drive" is the Shortcuts app's
        # own iCloud container (…/iCloud~is~workflow~my~workflows/Documents/),
        # NOT com~apple~CloudDocs. Balance watches that Shortcuts Documents
        # path so already-installed shortcuts keep working without a reinstall.
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.documentpicker.save",
            "WFWorkflowActionParameters": {
                "UUID": u_save,
                "WFAskWhereToSave": False,
                "WFSaveFileOverwrite": False,
                "WFFileStorageService": "iCloud Drive",
                "WFFileDestinationPath": token_string([
                    "/Balance Inbox/",
                    action_output(u_fmt, "Formatted Date"),
                    "-",
                    action_output(u_name, "Name"),
                ]),
                "WFInput": token_attachment(var_ref("Repeat Item")),
            },
        },
        # End Repeat
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_each,
                "UUID": u_each_end,
                "WFControlFlowMode": 2,
            },
        },
        # Quiet confirmation
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.notification",
            "WFWorkflowActionParameters": {
                "UUID": u_notify,
                "WFNotificationActionBody": "Saved to Balance Inbox. Open Balance on your Mac to import it.",
                "WFNotificationActionTitle": "Send to Balance",
            },
        },
    ]

    return {
        "WFQuickActionSurfaces": [],
        "WFWorkflowActions": actions,
        # Display name for the recipe; Add Shortcut still mainly follows the
        # .shortcut basename, which sign_and_open keeps as "Send to Balance".
        "WFWorkflowName": "Send to Balance",
        "WFWorkflowClientVersion": "4030.0.2",
        "WFWorkflowHasOutputFallback": False,
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowIcon": {
            # Green, receipt-ish glyph
            "WFWorkflowIconGlyphNumber": 59567,
            "WFWorkflowIconStartColor": 4292093695,  # green
        },
        "WFWorkflowImportQuestions": [],
        "WFWorkflowInputContentItemClasses": [
            "WFImageContentItem",
            "WFPDFContentItem",
            "WFGenericFileContentItem",
            "WFPhotoMediaContentItem",
        ],
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowTypes": ["ActionExtension"],
        "WFWorkflowNoInputBehavior": {
            "Name": "WFWorkflowNoInputBehaviorAskForInput",
            "Parameters": {
                "ItemClass": "WFGenericFileContentItem",
            },
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=OUT_DIR / "Send to Balance.shortcut",
        help="Unsigned .shortcut path (binary plist)",
    )
    args = parser.parse_args(argv)
    data = build()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    xml_path = args.out.with_suffix(".xml")
    with open(xml_path, "wb") as fh:
        plistlib.dump(data, fh, fmt=plistlib.FMT_XML, sort_keys=False)
    with open(args.out, "wb") as fh:
        plistlib.dump(data, fh, fmt=plistlib.FMT_BINARY, sort_keys=False)
    print(f"Wrote unsigned shortcut: {args.out}")
    print(f"XML twin for review:     {xml_path}")
    print("Sign on a Mac with iCloud: scripts/sign_shortcut.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
