SELECT 
    po.po_number, 
    gr.gr_number, 
    s.tax_id, s.name AS supplier_name,
    p.ean, 
    p.name AS product_name, 
    pl.ordered_qty, pl.unit_price_net,
    COALESCE(gl.received_qty, 0) AS received_qty
FROM purchase_orders po
JOIN suppliers s            
    ON s.id = po.supplier_id
JOIN po_lines pl
    ON pl.po_number = po.po_number
JOIN products p             
    ON p.id = pl.product_id
LEFT JOIN goods_receipts gr 
    ON gr.po_number = po.po_number
LEFT JOIN gr_lines gl       
    ON gl.gr_number = gr.gr_number AND gl.product_id = pl.product_id
WHERE po.po_number = 'PO/2026/00001'
-- input po number in where clause to check spscific po in order to process invioce in ERP
ORDER BY pl.line_no;