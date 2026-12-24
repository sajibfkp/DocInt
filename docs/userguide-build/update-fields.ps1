# Opens the generated guide in Word, fills in the table of contents, saves it, and exports a PDF copy.
param([string]$Docx = (Join-Path $PSScriptRoot "..\DocInt-User-Guide.docx"))
$Docx = (Resolve-Path $Docx).Path
$Pdf = [IO.Path]::ChangeExtension($Docx, ".pdf")
$word = New-Object -ComObject Word.Application
$word.Visible = $false
try {
    $doc = $word.Documents.Open($Docx)
    foreach ($toc in $doc.TablesOfContents) { $toc.Update() }
    $doc.Fields.Update() | Out-Null
    $doc.Save()
    $doc.ExportAsFixedFormat($Pdf, 17)   # 17 = wdExportFormatPDF
    try { $doc.Close() } catch { }
    Write-Host "updated $Docx"
    Write-Host "exported $Pdf"
} finally {
    try { $word.Quit() } catch { }
}
