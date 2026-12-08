# Copyright 2026 Jarsa
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import logging

from odoo import api, models, modules
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.tools import SQL

_logger = logging.getLogger(__name__)


class L10nMxSatDocument(models.Model):
    _inherit = "l10n_mx_sat.document"

    @api.model
    def _get_selectable_domain(self, company, partner=None, currency=None):
        domain = super()._get_selectable_domain(
            company, partner=partner, currency=currency
        )
        # A subquery: the bills may be many
        return domain + [
            Domain.custom(
                to_sql=lambda model, alias, query: SQL(
                    "%s NOT IN (%s)",
                    model._field_to_sql(alias, "uuid", query),
                    self._get_used_fiscal_folios(company),
                )
            )
        ]

    @api.model
    def _get_used_fiscal_folios(self, company):
        """SQL selecting the fiscal folios, in upper case, already registered
        in a vendor bill of ``company``, whether the user can read it or not."""
        Move = self.env["account.move"].sudo()
        query = Move._search(
            [
                ("company_id", "=", company.id),
                ("move_type", "in", ("in_invoice", "in_refund")),
                ("state", "!=", "cancel"),
                ("l10n_mx_edi_cfdi_uuid", "!=", False),
            ]
        )
        return query.select(
            SQL(
                "UPPER(%s)",
                Move._field_to_sql(query.table, "l10n_mx_edi_cfdi_uuid", query),
            )
        )

    def _check_purchase_reconcilable(self):
        # The base check only knows the CFDI is not selectable: tell the bill
        # that already has its fiscal folio, when that is the reason (not the
        # bill of the CFDI itself)
        try:
            return super()._check_purchase_reconcilable()
        except AccessError:
            raise
        except UserError:
            duplicate = (
                self.env["account.move"]
                .sudo()
                .search(
                    [
                        ("company_id", "=", self.company_id.id),
                        ("l10n_mx_edi_cfdi_uuid", "=ilike", self.uuid),
                        ("state", "!=", "cancel"),
                        ("id", "!=", self.vendor_bill_id.id),
                    ],
                    limit=1,
                )
            )
            if not duplicate:
                raise
            # The bill only to the users who can read it
            if not duplicate.with_env(self.env).has_access("read"):
                raise UserError(
                    self.env._(
                        "The fiscal folio %s is already registered in another bill.",
                        self.uuid,
                    )
                ) from None
            raise UserError(
                self.env._(
                    "The fiscal folio %(uuid)s is already registered in %(move)s.",
                    uuid=self.uuid,
                    move=duplicate.display_name,
                )
            ) from None

    def _check_purchase_billable(self):
        rejection = super()._check_purchase_billable()
        if rejection or not self._can_fetch_sat_status():
            return rejection
        status = self._fetch_sat_status()
        if status == "cancelled":
            return self.env._(
                "The CFDI %(uuid)s is cancelled in the SAT.", uuid=self.uuid
            )
        if status == "not_found":
            return self.env._(
                "The CFDI %(uuid)s was not found in the SAT.", uuid=self.uuid
            )
        return False

    @api.model
    def _can_fetch_sat_status(self):
        """No request to the SAT while testing: the tests of
        l10n_mx_sat_purchase run with this module installed. The tests that
        need it patch this method."""
        return not modules.module.current_test

    def _fetch_sat_status(self):
        """Ask the SAT for the status of the CFDI and store it.

        :return: ``valid``, ``cancelled``, ``not_found``, ``not_defined`` or
            ``error`` (the SAT could not be reached).
        """
        self.ensure_one()
        result = self.env["l10n_mx_edi.document"]._fetch_sat_status(
            self.issuer_rfc, self.receiver_rfc, self.total, self.uuid
        )
        status = result["value"]
        if status == "error":
            # Not blocking: the cron of l10n_mx_edi updates the status later
            _logger.info("%s: %s", self.uuid, result.get("error"))
        elif status in ("valid", "cancelled") and status != self.sat_status:
            self._sat_write({"sat_status": status})
        return status

    def _attach_cfdi(self, move, attachment, new=True):
        super()._attach_cfdi(move, attachment, new=new)
        if move.l10n_mx_edi_cfdi_uuid != self.uuid:
            _logger.warning(
                "The CFDI %s was not imported in %s, check the chatter of the bill.",
                self.uuid,
                move.display_name,
            )
            return
        if self.sat_status == "valid":
            # The status was just fetched, no need to wait for the cron.
            for document in move.l10n_mx_edi_document_ids.filtered(
                lambda d: d.state == "invoice_received" and d.sat_state != "valid"
            ):
                document._update_document_sat_state("valid")
