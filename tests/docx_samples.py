from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>
  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
  <Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>
  <Override PartName="/word/endnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.endnotes+xml"/>
  <Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>
</Types>
"""

PACKAGE_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

DOCUMENT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rIdHeader1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>
  <Relationship Id="rIdFooter1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>
  <Relationship Id="rIdFootnotes" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>
  <Relationship Id="rIdEndnotes" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes" Target="endnotes.xml"/>
  <Relationship Id="rIdComments" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>
  <Relationship Id="rIdHyper1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.invalid/" TargetMode="External"/>
</Relationships>
"""

DOCUMENT_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document
  xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
  xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p>
      <w:r><w:t>Main</w:t></w:r>
      <w:r><w:t>body</w:t></w:r>
      <w:r><w:t>text</w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:t>HV13.1</w:t></w:r>
      <w:r><w:t>ETCS zařízení</w:t></w:r>
      <w:r><w:t>AB12</w:t></w:r>
    </w:p>
    <w:p><w:r><w:t>ETCS</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Cell text</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>-B750</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
    <w:p>
      <w:hyperlink r:id="rIdHyper1">
        <w:r><w:t>External link</w:t></w:r>
      </w:hyperlink>
    </w:p>
    <w:p>
      <w:r><w:fldChar w:fldCharType="begin"/></w:r>
      <w:r><w:instrText> REF _Ref12345 \\h </w:instrText></w:r>
      <w:r><w:fldChar w:fldCharType="separate"/></w:r>
      <w:r><w:t>Displayed ref text</w:t></w:r>
      <w:r><w:fldChar w:fldCharType="end"/></w:r>
    </w:p>
    <w:p>
      <w:bookmarkStart w:id="5" w:name="visible-bookmark"/>
      <w:r><w:t>Bookmarked text</w:t></w:r>
      <w:bookmarkEnd w:id="5"/>
    </w:p>
    <w:p>
      <w:del><w:r><w:t>Deleted text</w:t></w:r></w:del>
      <w:r><w:t>Visible after deletion</w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:t>Line one</w:t></w:r>
      <w:r><w:br/><w:t>Line two</w:t><w:tab/><w:t>Tabbed</w:t></w:r>
    </w:p>
    <w:p><w:r><w:t>P001</w:t></w:r></w:p>
    <w:p><w:r><w:t>1234</w:t></w:r></w:p>
    <w:p><w:r><w:t xml:space="preserve">   </w:t></w:r></w:p>
  </w:body>
</w:document>
"""

HEADER_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:p><w:r><w:t>Header title</w:t></w:r></w:p>
</w:hdr>
"""

FOOTER_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:p><w:r><w:t>Footer text</w:t></w:r></w:p>
</w:ftr>
"""

COMMENTS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:comment w:id="0"><w:p><w:r><w:t>Comment text</w:t></w:r></w:p></w:comment>
</w:comments>
"""

FOOTNOTES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:footnote w:id="1"><w:p><w:r><w:t>Footnote text</w:t></w:r></w:p></w:footnote>
</w:footnotes>
"""

ENDNOTES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:endnote w:id="1"><w:p><w:r><w:t>Endnote text</w:t></w:r></w:p></w:endnote>
</w:endnotes>
"""


def write_candidate_docx(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES_XML)
        archive.writestr("_rels/.rels", PACKAGE_RELS_XML)
        archive.writestr("word/document.xml", DOCUMENT_XML)
        archive.writestr("word/_rels/document.xml.rels", DOCUMENT_RELS_XML)
        archive.writestr("word/header1.xml", HEADER_XML)
        archive.writestr("word/footer1.xml", FOOTER_XML)
        archive.writestr("word/comments.xml", COMMENTS_XML)
        archive.writestr("word/footnotes.xml", FOOTNOTES_XML)
        archive.writestr("word/endnotes.xml", ENDNOTES_XML)
    return path


def write_pipeline_test_config(
    tmp_path: Path,
    *,
    provider_kind: str = "llm_json",
    dry_run: bool = True,
    transport: str = "unconfigured",
    response_files: list[Path] | None = None,
) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    input_dir = tmp_path / "input"
    input_dir.mkdir(parents=True, exist_ok=True)

    (config_dir / "protected_patterns.example.json").write_text(
        """
{
  "patterns": [
    {
      "name": "project_designation",
      "pattern": "\\\\b(?:HV13\\\\.1|HV11\\\\.1|VV12\\\\.1|VV11\\\\.1)\\\\b",
      "kind": "exact",
      "preserve_reason": "Project car designations must remain unchanged."
    },
    {
      "name": "device_code",
      "pattern": "(?<!\\\\w)-[A-Z]\\\\d{1,4}\\\\b",
      "kind": "regex",
      "preserve_reason": "Device and item codes must remain unchanged."
    }
  ]
}
""".strip(),
        encoding="utf-8",
    )
    (config_dir / "protected_terms.example.tsv").write_text(
        """
term\tpreserve_reason\tnotes\tcase_sensitive
P001\tScreen labels must remain unchanged.\tTest screen label.\ttrue
P002\tScreen labels must remain unchanged.\tTest screen label.\ttrue
""".strip(),
        encoding="utf-8",
    )
    (config_dir / "terminology.example.json").write_text(
        """
{
  "entries": [
    {
      "source": "Cell text",
      "target": "Текст в клетка",
      "note": "Test glossary entry for a table cell."
    },
    {
      "source": "Displayed ref text",
      "target": "Показан референтен текст",
      "note": "Test glossary entry for field-result text.",
      "forbidden_alternatives": ["Показан текст"]
    },
    {
      "source": "Visible after deletion",
      "target": "Видим след изтриване",
      "note": "Test glossary entry for visible text after a deleted run."
    }
  ]
}
""".strip(),
        encoding="utf-8",
    )
    (config_dir / "abbreviations.example.csv").write_text(
        """
source,target,preserve,notes,case_sensitive
AC,AC,true,International abbreviation remains unchanged.,true
DC,DC,true,International abbreviation remains unchanged.,true
Wi-Fi,Wi-Fi,true,International abbreviation remains unchanged.,true
CAN,CAN,true,International abbreviation remains unchanged.,true
ADD,ADD,true,International abbreviation remains unchanged.,true
ETCS,ETCS,true,International abbreviation remains unchanged.,true
GPS,GPS,true,International abbreviation remains unchanged.,true
HVAC,HVAC,true,International abbreviation remains unchanged.,true
AB12,АБ12,false,Test document-specific abbreviation mapping.,true
""".strip(),
        encoding="utf-8",
    )
    write_candidate_docx(input_dir / "manual.docx")

    response_file_lines = ""
    if response_files:
        serialized = ", ".join(f'"{path.as_posix()}"' for path in response_files)
        response_file_lines = f"\nresponse_files = [{serialized}]"

    config_path = config_dir / "pipeline.example.toml"
    config_path.write_text(
        f"""
[project]
name = "test"
source_language = "cs"
target_language = "bg"

[paths]
source_docx = "input/manual.docx"
working_dir = "work"
output_dir = "output"

[artifacts]
layout = "hybrid"
reuse_existing = true

[logging]
level = "INFO"
json = false

[provider]
kind = "{provider_kind}"
dry_run = {"true" if dry_run else "false"}
transport = "{transport}"{response_file_lines}

[protection]
patterns_file = "config/protected_patterns.example.json"
protected_terms_files = ["config/protected_terms.example.tsv"]

[terminology]
glossary_file = "config/terminology.example.json"
abbreviation_files = ["config/abbreviations.example.csv"]

[qa]
fail_on_error = true
""".strip(),
        encoding="utf-8",
    )
    return config_path
