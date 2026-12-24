# Test results

**79 tests, 79 passed, 0 failed, 0 errors** — run time 51 s (includes starting a private PostgreSQL and real OCR).

Run: `cd backend; .\.venv\Scripts\python -m pytest`. JUnit XML: `docs/test-results.xml`; console log: `docs/test-results-raw.txt`.

The API tests use a real embedded PostgreSQL + pgvector and the real OCR engine. LLM providers are replaced by fakes (fixed JSON answers, failing providers, a deterministic hash embedder), so the tests are repeatable and need no network.

| Test file | Covers | Passed |
|---|---|---|
| `test_api.py` | API end to end on real PostgreSQL: auth, upload rejection, size limit, full pipeline, failures and reprocessing, transient retry, resolving issues, duplicate invoice and duplicate file, manual correction + audit, keyword / semantic / filtered search, SQL-injection input, PDF↔Excel cross-check, 404s | 13/13 |
| `test_extraction.py` | AI extraction: normalisation, LLM output used when grounded, invented values discarded, nulls kept, fallback cloud → local, circuit breaker, invalid JSON, rule-based extractor on every layout, multi-invoice segmentation, multi-page invoice, spreadsheet register mapping, AI/rules disagreement | 26/26 |
| `test_processing.py` | Document processing: type detection, PDF text layer, OCR on scans and images, multi-frame TIFF, poor-quality JPEG, spreadsheets (XLSX multi-sheet, XLS, CSV), corrupted, encrypted and truncated files | 25/25 |
| `test_validation.py` | Validation rules (missing, numeric, dates, currency, line math, subtotal, total, tax rate, duplicates, confidence) and cross verification | 15/15 |

## test_api.py

| Test | Result | Time (s) |
|---|---|---|
| test_auth_required | passed | 9.91 |
| test_upload_rejects_unsupported_and_empty | passed | 0.52 |
| test_upload_too_large | passed | 0.34 |
| test_full_pipeline_and_results | passed | 17.62 |
| test_corrupted_file_fails_and_can_be_reprocessed | passed | 0.61 |
| test_transient_error_is_retried | passed | 0.44 |
| test_duplicate_invoice_detected | passed | 0.53 |
| test_identical_file_flagged | passed | 0.49 |
| test_manual_correction_revalidates_and_audits | passed | 0.47 |
| test_search_keyword_semantic_and_filters | passed | 0.62 |
| test_crosscheck_pdf_vs_excel | passed | 0.54 |
| test_unknown_ids_are_404 | passed | 0.12 |
| test_resolving_issues_updates_status | passed | 0.48 |

## test_extraction.py

| Test | Result | Time (s) |
|---|---|---|
| test_parse_amount[1,234.56-1234.56] | passed | 0.00 |
| test_parse_amount[1.234,56-1234.56] | passed | 0.00 |
| test_parse_amount[\u20ac 12,50-12.50] | passed | 0.00 |
| test_parse_amount[(45.00)--45.00] | passed | 0.00 |
| test_parse_amount[USD 2,000-2000] | passed | 0.00 |
| test_parse_amount[abc-None] | passed | 0.00 |
| test_parse_date_formats | passed | 0.00 |
| test_llm_result_used_when_grounded | passed | 0.00 |
| test_hallucinated_values_are_discarded | passed | 0.00 |
| test_missing_values_stay_null | passed | 0.00 |
| test_falls_back_to_second_provider_when_cloud_fails | passed | 0.00 |
| test_circuit_breaker_skips_dead_provider | passed | 0.00 |
| test_all_providers_down_uses_rules | passed | 0.00 |
| test_invalid_json_from_model_uses_rules | passed | 0.00 |
| test_no_provider_configured_uses_rules | passed | 0.00 |
| test_rules_match_labels_on_digital_layouts[pdf_classic_1.pdf] | passed | 0.01 |
| test_rules_match_labels_on_digital_layouts[pdf_twocol_1.pdf] | passed | 0.01 |
| test_rules_match_labels_on_digital_layouts[pdf_minimal_1.pdf] | passed | 0.01 |
| test_rules_match_labels_on_digital_layouts[pdf_receipt_1.pdf] | passed | 0.01 |
| test_multi_invoice_pdf_is_segmented | passed | 0.01 |
| test_multipage_invoice_stays_one_segment | passed | 0.01 |
| test_register_xlsx_joins_header_and_line_sheets | passed | 0.01 |
| test_csv_register_with_decimal_commas | passed | 0.00 |
| test_form_style_xlsx_goes_through_text_extraction | passed | 0.01 |
| test_ai_and_rules_disagreement_is_flagged | passed | 0.00 |
| test_ocr_dates_without_spaces | passed | 0.00 |

## test_processing.py

| Test | Result | Time (s) |
|---|---|---|
| test_sniff_supported[pdf_classic_1.pdf-pdf] | passed | 0.00 |
| test_sniff_supported[image_classic_1.png-image] | passed | 0.00 |
| test_sniff_supported[image_classic_3.jpg-image] | passed | 0.00 |
| test_sniff_supported[image_multipage.tiff-image] | passed | 0.00 |
| test_sniff_supported[register_2026.xlsx-xlsx] | passed | 0.00 |
| test_sniff_supported[ledger_legacy.xls-xls] | passed | 0.00 |
| test_sniff_supported[payables_export.csv-csv] | passed | 0.00 |
| test_sniff_rejects_fake_image | passed | 0.00 |
| test_sniff_rejects_empty | passed | 0.00 |
| test_sniff_rejects_extension_mismatch | passed | 0.00 |
| test_sniff_rejects_unknown_extension | passed | 0.00 |
| test_boxes_to_lines_keeps_table_rows_together | passed | 0.00 |
| test_digital_pdf_uses_text_layer | passed | 0.01 |
| test_multipage_pdf | passed | 0.01 |
| test_scanned_pdf_falls_back_to_ocr | passed | 2.52 |
| test_corrupted_pdf_raises | passed | 0.00 |
| test_encrypted_pdf_raises | passed | 0.00 |
| test_png_ocr | passed | 4.14 |
| test_multiframe_tiff_gives_one_page_per_frame | passed | 5.88 |
| test_poor_quality_jpeg_still_reads_text | passed | 4.84 |
| test_truncated_image_raises | passed | 0.01 |
| test_xlsx_multiple_sheets | passed | 0.02 |
| test_xls_legacy | passed | 0.04 |
| test_csv_semicolon_cp1252 | passed | 0.01 |
| test_corrupted_xlsx_raises | passed | 0.00 |

## test_validation.py

| Test | Result | Time (s) |
|---|---|---|
| test_clean_invoice_passes | passed | 0.00 |
| test_missing_required_field_needs_review | passed | 0.00 |
| test_missing_optional_field_is_warning_only | passed | 0.00 |
| test_total_mismatch | passed | 0.00 |
| test_rounding_within_tolerance_is_accepted | passed | 0.00 |
| test_subtotal_vs_line_items | passed | 0.00 |
| test_line_item_math | passed | 0.00 |
| test_lines_total_mismatch_without_subtotal | passed | 0.00 |
| test_negative_and_absurd_numbers | passed | 0.00 |
| test_future_date_and_bad_currency | passed | 0.00 |
| test_unusual_tax_rate | passed | 0.00 |
| test_duplicate_invoice | passed | 0.00 |
| test_low_confidence_and_ungrounded_notes_flag_review | passed | 0.00 |
| test_crosscheck_match_and_mismatch | passed | 0.00 |
| test_crosscheck_reports_missing_counterpart | passed | 0.00 |
