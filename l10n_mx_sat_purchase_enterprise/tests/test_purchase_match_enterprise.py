# Copyright 2026 Jarsa
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.l10n_mx_sat_purchase.models.l10n_mx_sat_document import (
    L10nMxSatDocument as BaseDocument,
)
from odoo.addons.l10n_mx_sat_purchase.tests.common import PurchaseMatchCommon
from odoo.addons.l10n_mx_sat_purchase_enterprise.models.l10n_mx_sat_document import (
    L10nMxSatDocument as EnterpriseDocument,
)

LOGGER = "odoo.addons.l10n_mx_sat_purchase_enterprise.models.l10n_mx_sat_document"
_FETCH = (
    "odoo.addons.l10n_mx_edi.models.l10n_mx_edi_document."
    "L10n_Mx_EdiDocument._fetch_sat_status"
)


@tagged("post_install", "-at_install")
class TestPurchaseMatchEnterprise(PurchaseMatchCommon, TransactionCase):
    """The checks of l10n_mx_edi on the CFDIs billed from purchase orders.
    The tests of l10n_mx_sat_purchase run with this module installed too."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The SAT is asked while testing too, its answer patched
        cls.startClassPatcher(
            patch.object(
                cls.registry["l10n_mx_sat.document"],
                "_can_fetch_sat_status",
                return_value=True,
            )
        )

    def _match(self, document=None, order=None):
        document = document or self.document
        concepts = document._get_purchase_concepts()
        document.action_purchase_match(
            concepts.ids, (order or self.order).order_line.ids
        )
        return document

    def _create_bill(self, status="valid", document=None):
        document = self._match(document)
        with patch(_FETCH, return_value={"value": status}) as fetch:
            action = document.action_purchase_create_bill()
        fetch.assert_called_once()
        return action

    def _assertRejected(self, action, message):
        self.assertEqual(action["tag"], "display_notification")
        self.assertIn(message, action["params"]["message"])
        self.assertFalse(self.document.vendor_bill_id)
        self.assertFalse(self.order.invoice_ids)

    def _selectable(self):
        result = self.env["l10n_mx_sat.document"].get_purchase_documents(
            self.vendor.id, selectable=True
        )
        return {values["id"] for values in result["records"]}

    def test_create_bill_edi_document(self):
        self._create_bill()
        move = self.order.invoice_ids
        self.assertEqual(self.document.vendor_bill_id, move)
        self.assertEqual(move.l10n_mx_edi_cfdi_uuid, self.document.uuid)
        edi_document = move.l10n_mx_edi_document_ids
        self.assertEqual(edi_document.state, "invoice_received")
        self.assertEqual(edi_document.sat_state, "valid")
        self.assertEqual(self.document.sat_status, "valid")

    def _create_manual_bill(self, amount=1422.41):
        return self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.vendor.id,
                "currency_id": self.mxn.id,
                "invoice_date": "2026-02-10",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Captured by hand",
                            "price_unit": amount,
                            "tax_ids": [Command.set(self.tax.ids)],
                        }
                    )
                ],
            }
        )

    def _create_bill_with_xml(self, document=None, amount=1422.41):
        """A bill with the XML of the CFDI uploaded by hand, not linked."""
        document = document or self.document
        move = self._create_manual_bill(amount)
        with patch(_FETCH, return_value={"value": "valid"}):
            document.action_purchase_link_bill(move.id, force=True)
        document._sat_write({"vendor_bill_id": False})
        self.assertEqual(move.l10n_mx_edi_cfdi_uuid, document.uuid)
        return move

    def _bill_ids(self, document=None):
        return [
            values["id"] for values in (document or self.document).get_purchase_bills()
        ]

    def test_link_bill_with_the_xml(self):
        move = self._create_bill_with_xml(amount=1000.0)
        exact = self._create_manual_bill()
        # Only that bill has its fiscal folio: the CFDI is still billable,
        # and that bill comes first, even if another total is closer
        self.assertIn(self.document.id, self._selectable())
        self.document._check_purchase_reconcilable()
        self.assertEqual(self._bill_ids(), [move.id, exact.id])
        # Billed apart, the fiscal folio would be twice
        with self.assertRaisesRegex(UserError, "link the CFDI to that bill"):
            self._create_bill()
        # Nor linked to another bill: the fiscal folio would be twice
        with self.assertRaisesRegex(UserError, "link the CFDI to that bill"):
            self.document.action_purchase_link_bill(exact.id, force=True)
        attachments = move.attachment_ids
        with patch(_FETCH, return_value={"value": "valid"}):
            self.document.action_purchase_link_bill(move.id, force=True)
        # Linked only: its XML is not imported again
        self.assertEqual(self.document.vendor_bill_id, move)
        self.assertEqual(move.attachment_ids, attachments)
        self.assertEqual(len(move.l10n_mx_edi_document_ids), 1)
        self.assertEqual(
            len(
                move.message_ids.filtered(
                    lambda m: "Bill linked to the SAT CFDI" in (m.body or "")
                )
            ),
            2,
        )

    def test_fiscal_folio_in_the_bill_of_another_cfdi(self):
        # The XML of the CFDI uploaded by hand in the bill of another CFDI:
        # the CFDI cannot be linked to it
        move = self._create_bill_with_xml()
        other = self._create_document(
            "AAAAAAAA-0000-0000-0000-000000000903", folio="903"
        )
        other._sat_write({"vendor_bill_id": move.id})
        self.assertNotIn(self.document.id, self._selectable())
        with self.assertRaises(UserError) as error:
            self.document.action_purchase_create_bill()
        self.assertEqual(
            str(error.exception),
            f"The fiscal folio {self.document.uuid} is already registered in "
            f"{move.display_name}.",
        )

    def test_bill_with_the_xml_of_another_cfdi(self):
        other = self._create_document(
            "AAAAAAAA-0000-0000-0000-000000000901", folio="901"
        )
        move = self._create_bill_with_xml(other)
        self.assertEqual(self._bill_ids(other), [move.id])
        self.assertNotIn(move.id, self._bill_ids())
        with self.assertRaisesRegex(UserError, "can only be linked"):
            self.document.action_purchase_link_bill(move.id, force=True)
        self.assertFalse(self.document.vendor_bill_id)

    def test_link_existing_bill_edi_document(self):
        move = self._create_manual_bill()
        with patch(_FETCH, return_value={"value": "valid"}) as fetch:
            self.document.action_purchase_link_bill(move.id)
        fetch.assert_called_once()
        # The XML imported as for a bill created from the CFDI, its lines kept
        self.assertEqual(self.document.vendor_bill_id, move)
        self.assertEqual(move.l10n_mx_edi_cfdi_uuid, self.document.uuid)
        self.assertEqual(move.l10n_mx_edi_document_ids.sat_state, "valid")
        self.assertEqual(move.invoice_line_ids.mapped("name"), ["Captured by hand"])

    def test_link_existing_bill_cancelled_in_sat(self):
        move = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.vendor.id,
                "currency_id": self.mxn.id,
            }
        )
        with patch(_FETCH, return_value={"value": "cancelled"}):
            action = self.document.action_purchase_link_bill(move.id, force=True)
        self._assertRejected(action, "is cancelled in the SAT")
        self.assertFalse(move.l10n_mx_edi_document_ids)

    def test_cancelled_in_sat(self):
        self._assertRejected(self._create_bill("cancelled"), "is cancelled in the SAT")
        # The status fetched is kept: the CFDI is no longer proposed
        self.assertEqual(self.document.sat_status, "cancelled")
        self.assertNotIn(self.document.id, self._selectable())

    def test_not_found_in_sat(self):
        self._assertRejected(self._create_bill("not_found"), "was not found in the SAT")
        self.assertIn(self.document.id, self._selectable())

    def test_sat_unreachable_does_not_block(self):
        # Not even a warning: the cron of l10n_mx_edi updates the status later
        with self.assertLogs(LOGGER, "INFO") as logs:
            self._create_bill("error")
        self.assertEqual(self.document.vendor_bill_id, self.order.invoice_ids)
        self.assertEqual({record.levelname for record in logs.records}, {"INFO"})

    def test_no_request_while_testing(self):
        # Out of these tests (e.g. the ones of l10n_mx_sat_purchase), no
        # request to the SAT
        with (
            patch.object(
                self.registry["l10n_mx_sat.document"],
                "_can_fetch_sat_status",
                EnterpriseDocument._can_fetch_sat_status,
            ),
            patch(_FETCH) as fetch,
        ):
            self._match().action_purchase_create_bill()
        fetch.assert_not_called()
        self.assertTrue(self.document.vendor_bill_id)

    def test_sat_asked_once(self):
        # Neither matching nor suggesting ask the SAT: only billing, once
        with patch(_FETCH, return_value={"value": "valid"}) as fetch:
            self._match()
            self.document.action_purchase_unmatch()
            self.document.action_purchase_suggest()
            fetch.assert_not_called()
            self.document.action_purchase_create_bill()
        fetch.assert_called_once()

    def test_rejected_by_another_module(self):
        # A reason of another check first: the SAT is not asked
        with (
            patch.object(
                BaseDocument, "_check_purchase_billable", return_value="Not today."
            ),
            patch(_FETCH) as fetch,
        ):
            action = self._match().action_purchase_create_bill()
        fetch.assert_not_called()
        self._assertRejected(action, "Not today.")

    def test_cfdi_not_imported(self):
        # The XML is not imported: the bill has no EDI document to update
        with (
            patch.object(
                self.registry["account.move"],
                "_extend_with_attachments",
                lambda *args, **kwargs: None,
            ),
            self.assertLogs(LOGGER, "WARNING") as logs,
        ):
            self._create_bill()
        self.assertIn("was not imported", logs.output[0])
        move = self.document.vendor_bill_id
        self.assertFalse(move.l10n_mx_edi_cfdi_uuid)
        self.assertFalse(move.l10n_mx_edi_document_ids)

    def test_fiscal_folio_already_registered(self):
        self._create_bill()
        self.assertNotIn(self.document.id, self._selectable())
        # Billed in its own bill: the message of the base module
        with self.assertRaisesRegex(UserError, "cannot be billed"):
            self.document.action_purchase_create_bill()
        # Unlinked from the bill, the CFDI can only be linked to it again
        self.document._sat_write({"vendor_bill_id": False})
        self.assertIn(self.document.id, self._selectable())
        second_order = self._create_order()
        with self.assertRaisesRegex(UserError, "link the CFDI to that bill"):
            self.document.action_purchase_create_bill()
        # In a second bill too, the fiscal folio alone blocks it
        twin = self._create_manual_bill()
        twin.flush_recordset()
        self.env.cr.execute(
            "UPDATE account_move SET l10n_mx_edi_cfdi_uuid = %s WHERE id = %s",
            [self.document.uuid, twin.id],
        )
        twin.invalidate_recordset()
        self.assertNotIn(self.document.id, self._selectable())
        concepts = self.document._get_purchase_concepts()
        # In two bills: none to link the CFDI to
        for action in (
            lambda: self.document.action_purchase_match(
                concepts.ids, second_order.order_line.ids
            ),
            self.document.action_purchase_create_bill,
        ):
            with self.assertRaises(UserError) as error:
                action()
            self.assertRegex(str(error.exception), r"is already registered in .*\.$")
            self.assertNotIn("link the CFDI", str(error.exception))
        # A user who does not reconcile gets the access error, not the folio
        user = self.env["res.users"].create(
            {
                "name": "Accountant",
                "login": "sat_purchase_accountant",
                "group_ids": [Command.set(self.env.ref("base.group_user").ids)],
            }
        )
        with self.assertRaises(AccessError):
            self.document.with_user(user).action_purchase_create_bill()
        self.assertFalse(second_order.invoice_ids)
        # Once its bills are cancelled, the CFDI can be billed again
        self.order.invoice_ids.with_context(
            l10n_mx_sat_cancel_confirmed=True
        ).button_cancel()
        twin.button_cancel()
        self.assertIn(self.document.id, self._selectable())

    def test_fiscal_folio_in_a_bill_not_readable(self):
        # The fiscal folio is used whether the user can read the bill or not;
        # the bill is named only to who can read it
        self._create_bill()
        bill = self.document.vendor_bill_id
        self.document._sat_write({"vendor_bill_id": False})
        # A global rule: the users but the superuser of the test cannot read it
        self.env["ir.rule"].create(
            {
                "name": "Not the bill",
                "model_id": self.env["ir.model"]._get_id("account.move"),
                "domain_force": f"[('id', '!=', {bill.id})]",
            }
        )
        user = self.env["res.users"].create(
            {
                "name": "Reconciler",
                "login": "sat_purchase_reconciler",
                "company_ids": [Command.set(self.company.ids)],
                "company_id": self.company.id,
                "group_ids": [
                    Command.set(
                        [
                            self.env.ref("purchase.group_purchase_user").id,
                            self.env.ref("account.group_account_invoice").id,
                            self.env.ref(
                                "l10n_mx_sat_purchase.group_sat_purchase_reconcile"
                            ).id,
                        ]
                    )
                ],
            }
        )
        self.assertFalse(bill.with_user(user).has_access("read"))
        documents = self.env["l10n_mx_sat.document"].with_user(user)
        # Still proposed: who can read the bill links the CFDI to it
        result = documents.get_purchase_documents(self.vendor.id, selectable=True)
        self.assertIn(self.document.id, {values["id"] for values in result["records"]})
        with self.assertRaises(UserError) as error:
            self.document.with_user(user).action_purchase_create_bill()
        self.assertEqual(
            str(error.exception),
            f"The fiscal folio {self.document.uuid} is already registered in "
            "another bill.",
        )

    def test_not_selectable_for_another_reason(self):
        # A cancelled CFDI without a bill keeps the message of the base module
        self.document._sat_write({"sat_status": "cancelled"})
        with self.assertRaisesRegex(UserError, "cannot be billed"):
            self._match()
