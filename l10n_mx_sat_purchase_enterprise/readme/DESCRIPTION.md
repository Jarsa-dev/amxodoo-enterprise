This module adapts `l10n_mx_sat_purchase` to the Enterprise Mexican
localization (`l10n_mx_edi`).

When a CFDI downloaded from the SAT is reconciled with purchase orders:

- CFDIs whose fiscal folio is already registered in a vendor bill are not
  proposed as not billed, and cannot be matched nor billed. When a single
  bill not linked to a SAT CFDI has it (its XML uploaded by hand), the CFDI
  is still proposed, but only to be linked to that bill: it is the first of
  the bills to link, and linking it does not import the XML again.
- A bill with the fiscal folio of another CFDI is not proposed to link, nor
  can be linked.
- The status of the fiscal folio is validated against the SAT before the bill
  is created: cancelled or unknown CFDIs are rejected, and the status fetched
  is kept. When the SAT cannot be reached, the bill is created.
- The XML is imported by the standard CFDI importer, so the bill gets its
  `l10n_mx_edi.document` in the *Received* state with the fiscal folio and the
  SAT status already set.
