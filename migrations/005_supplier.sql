-- Who issued the invoice (purchase invoices: the supplier; the existing `customer` column is the billed party).
ALTER TABLE invoices ADD COLUMN supplier TEXT;
CREATE INDEX idx_invoices_owner_supplier ON invoices (owner_id, lower(supplier));
