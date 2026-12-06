"""Canvas QTI 1.2 / 2.1 and CSV quiz importer & exporter (Python stdlib only)."""

import csv
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile

LETTERS = "ABCDEFGH"


def _strip_ns(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _clean_html(raw):
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"</p\s*>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _text_of(elem):
    if elem is None:
        return ""
    raw = "".join(elem.itertext())
    return _clean_html(raw)


def _slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s or "canvas-quiz")[:48]


def _parse_qti12(root):
    title = ""
    assessment = next((e for e in root.iter() if _strip_ns(e.tag) == "assessment"), None)
    if assessment is not None:
        title = (assessment.attrib.get("title") or "").strip()

    questions = []
    for item in root.iter():
        if _strip_ns(item.tag) != "item":
            continue
        pres = next((c for c in item if _strip_ns(c.tag) == "presentation"), None)
        if pres is None:
            continue

        # Stem: material directly inside presentation (or flow -> material)
        stem_parts = []
        for child in pres:
            tag = _strip_ns(child.tag)
            if tag == "material":
                for mt in child.iter():
                    if _strip_ns(mt.tag) == "mattext":
                        t = _text_of(mt)
                        if t:
                            stem_parts.append(t)
            elif tag == "flow":
                for sub in child:
                    if _strip_ns(sub.tag) == "material":
                        for mt in sub.iter():
                            if _strip_ns(mt.tag) == "mattext":
                                t = _text_of(mt)
                                if t:
                                    stem_parts.append(t)

        # Single-choice response_lid
        resp_lid = next((e for e in pres.iter() if _strip_ns(e.tag) == "response_lid"), None)
        if resp_lid is None:
            continue
        if (resp_lid.attrib.get("rcardinality") or "Single").lower() == "multiple":
            # Only single-answer MCQs map cleanly to CopyTrap options
            pass

        choices = []
        ident_to_key = {}
        for lbl in resp_lid.iter():
            if _strip_ns(lbl.tag) != "response_label":
                continue
            ident = lbl.attrib.get("ident") or ""
            txt = ""
            for mt in lbl.iter():
                if _strip_ns(mt.tag) == "mattext":
                    txt = _text_of(mt)
                    if txt:
                        break
            if not txt:
                txt = _text_of(lbl)
            if txt and len(choices) < 8:
                key = LETTERS[len(choices)]
                choices.append({"key": key, "text": txt[:500]})
                if ident:
                    ident_to_key[ident] = key

        stem = " ".join(stem_parts).strip()[:2000]
        if not stem or len(choices) < 2:
            continue

        # Determine correct answer from resprocessing
        answer = ""
        for rc in item.iter():
            if _strip_ns(rc.tag) != "respcondition":
                continue
            has_positive = False
            for sv in rc.iter():
                if _strip_ns(sv.tag) == "setvar":
                    try:
                        if float((sv.text or "0").strip()) > 0:
                            has_positive = True
                    except ValueError:
                        pass
            if not has_positive:
                continue
            for ve in rc.iter():
                if _strip_ns(ve.tag) == "varequal":
                    val = (ve.text or "").strip()
                    if val in ident_to_key:
                        answer = ident_to_key[val]
                        break
            if answer:
                break

        if not answer:
            answer = choices[0]["key"]

        # Optional embedded CopyTrap metadata in itemmetadata
        decoys = []
        for mf in item.iter():
            if _strip_ns(mf.tag) == "fieldlabel" and (mf.text or "").strip() == "copytrap_decoys":
                parent = next((p for p in item.iter() if mf in list(p)), None)
                if parent is not None:
                    fe = next((c for c in parent if _strip_ns(c.tag) == "fieldentry"), None)
                    if fe is not None and fe.text:
                        try:
                            raw_d = json.loads(fe.text)
                            for d in raw_d:
                                if isinstance(d, dict) and d.get("text") and d.get("trap") in {c["key"] for c in choices} and d["trap"] != answer:
                                    decoys.append({"text": str(d["text"])[:2000], "trap": d["trap"]})
                        except ValueError:
                            pass

        qid = f"q{len(questions) + 1}"
        questions.append({
            "id": qid,
            "stem": stem,
            "options": choices,
            "answer": answer,
            "decoys": decoys[:6],
        })
        if len(questions) >= 200:
            break

    return title, questions


def _parse_qti21(root):
    title = (root.attrib.get("title") or "").strip()
    correct_idents = set()
    for rd in root.iter():
        if _strip_ns(rd.tag) == "responseDeclaration":
            for val in rd.iter():
                if _strip_ns(val.tag) == "value" and val.text:
                    correct_idents.add(val.text.strip())

    questions = []
    for ci in root.iter():
        if _strip_ns(ci.tag) != "choiceInteraction":
            continue
        prompt = next((c for c in ci if _strip_ns(c.tag) == "prompt"), None)
        stem = _text_of(prompt)[:2000]
        if not stem:
            # Try itemBody paragraphs before choiceInteraction
            ib = next((e for e in root.iter() if _strip_ns(e.tag) == "itemBody"), None)
            if ib is not None:
                stem = " ".join(_text_of(c) for c in ib if _strip_ns(c.tag) in ("p", "div")).strip()[:2000]
        choices = []
        answer = ""
        for sc in ci:
            if _strip_ns(sc.tag) != "simpleChoice":
                continue
            ident = sc.attrib.get("identifier") or ""
            txt = _text_of(sc)[:500]
            if txt and len(choices) < 8:
                key = LETTERS[len(choices)]
                choices.append({"key": key, "text": txt})
                if ident in correct_idents and not answer:
                    answer = key
        if stem and len(choices) >= 2:
            questions.append({
                "id": f"q{len(questions) + 1}",
                "stem": stem,
                "options": choices,
                "answer": answer or choices[0]["key"],
                "decoys": [],
            })
    return title, questions


def parse_qti_xml(xml_bytes):
    root = ET.fromstring(xml_bytes)
    tag = _strip_ns(root.tag)
    if tag == "assessmentItem":
        return _parse_qti21(root)
    title, qs = _parse_qti12(root)
    if not qs and any(_strip_ns(e.tag) == "choiceInteraction" for e in root.iter()):
        return _parse_qti21(root)
    return title, qs


def parse_csv_quiz(csv_bytes):
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return "", []
    fields = {f.strip().lower(): f for f in reader.fieldnames if f}
    questions = []
    for row in reader:
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        stem = norm.get("stem") or norm.get("question") or norm.get("prompt") or ""
        if not stem:
            continue
        opts = []
        for idx, letter in enumerate(LETTERS):
            val = (
                norm.get(letter.lower())
                or norm.get(f"choice_{letter.lower()}")
                or norm.get(f"option_{letter.lower()}")
                or norm.get(f"choice {letter.lower()}")
                or norm.get(f"option {letter.lower()}")
                or ""
            )
            if val:
                opts.append({"key": LETTERS[len(opts)], "text": val[:500]})
        if len(opts) < 2:
            continue
        ans_raw = (norm.get("answer") or norm.get("correct") or "A").strip()
        ans_upper = ans_raw.upper()
        if ans_upper in {o["key"] for o in opts}:
            answer = ans_upper
        else:
            match = next((o["key"] for o in opts if o["text"].lower() == ans_raw.lower()), None)
            answer = match or opts[0]["key"]
        decoys = []
        for n in ("", "1", "2", "3"):
            dt = norm.get(f"decoy{n}") or norm.get(f"lookalike{n}") or ""
            tr = (norm.get(f"trap{n}") or "").upper()
            if dt and tr in {o["key"] for o in opts} and tr != answer:
                decoys.append({"text": dt[:2000], "trap": tr})
        questions.append({
            "id": f"q{len(questions) + 1}",
            "stem": stem[:2000],
            "options": opts,
            "answer": answer,
            "decoys": decoys[:6],
        })
        if len(questions) >= 200:
            break
    return "", questions


def parse_quiz_upload(filename, raw_bytes):
    """Parse a Canvas QTI .zip, QTI .xml, or .csv into a CopyTrap quiz draft."""
    name = (filename or "").lower()
    if name.endswith(".zip") or raw_bytes[:2] == b"PK":
        title = ""
        questions = []
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            xml_names = [n for n in zf.namelist()
                         if n.lower().endswith(".xml") and not n.lower().endswith("imsmanifest.xml")
                         and "assessment_meta" not in n.lower()]
            # Prefer non-manifest files; fallback to any xml
            if not xml_names:
                xml_names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
            for xml_name in sorted(xml_names):
                try:
                    t, qs = parse_qti_xml(zf.read(xml_name))
                except ET.ParseError:
                    continue
                if t and not title:
                    title = t
                for q in qs:
                    q["id"] = f"q{len(questions) + 1}"
                    questions.append(q)
                    if len(questions) >= 200:
                        break
                if len(questions) >= 200:
                    break
        if not questions:
            raise ValueError("No multiple-choice questions found inside the QTI zip package.")
        title = title or re.sub(r"\.zip$", "", filename or "Canvas QTI Quiz", flags=re.I)
        return {"id": _slug(title), "title": title[:200], "notice": True, "questions": questions}

    if name.endswith(".csv"):
        title, questions = parse_csv_quiz(raw_bytes)
        if not questions:
            raise ValueError("No valid questions found in CSV. Include 'question', 'A', 'B', ..., 'answer' columns.")
        title = re.sub(r"\.csv$", "", filename or "Imported Quiz", flags=re.I)
        return {"id": _slug(title), "title": title[:200], "notice": True, "questions": questions}

    if name.endswith(".json"):
        obj = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(obj, dict) or not obj.get("questions"):
            raise ValueError("JSON file does not contain a quiz.")
        return obj

    # Default: QTI XML
    title, questions = parse_qti_xml(raw_bytes)
    if not questions:
        raise ValueError("No multiple-choice questions found in the QTI XML file.")
    title = title or re.sub(r"\.xml$", "", filename or "Canvas QTI Quiz", flags=re.I)
    return {"id": _slug(title), "title": title[:200], "notice": True, "questions": questions}


def export_qti_zip(quiz):
    """Build a Canvas-compatible QTI 1.2 .zip package for `quiz`."""
    qid = quiz["id"]
    title = html.escape(quiz.get("title") or qid)
    items_xml = []
    for idx, q in enumerate(quiz.get("questions") or [], 1):
        ident = html.escape(f"{qid}_{q['id']}")
        stem = html.escape(q["stem"])
        labels_xml = []
        correct_ident = ""
        for opt in q.get("options") or []:
            oid = html.escape(f"{ident}_{opt['key']}")
            if opt["key"] == q.get("answer"):
                correct_ident = oid
            labels_xml.append(
                f'<response_label ident="{oid}">'
                f'<material><mattext texttype="text/plain">{html.escape(opt["text"])}</mattext></material>'
                f'</response_label>'
            )
        meta_xml = ""
        if q.get("decoys"):
            meta_xml = (
                "<itemmetadata><qtimetadata><qtimetadatafield>"
                "<fieldlabel>copytrap_decoys</fieldlabel>"
                f"<fieldentry>{html.escape(json.dumps(q['decoys']))}</fieldentry>"
                "</qtimetadatafield></qtimetadata></itemmetadata>"
            )
        items_xml.append(
            f'<item ident="{ident}" title="Question {idx}">'
            f'{meta_xml}'
            f'<presentation><material><mattext texttype="text/plain">{stem}</mattext></material>'
            f'<response_lid ident="response1" rcardinality="Single"><render_choice>'
            f'{"".join(labels_xml)}'
            f'</render_choice></response_lid></presentation>'
            f'<resprocessing><outcomes><decvar maxvalue="100" minvalue="0" varname="SCORE" vartype="Decimal"/></outcomes>'
            f'<respcondition continue="No"><conditionvar><varequal respident="response1">{correct_ident}</varequal></conditionvar>'
            f'<setvar action="Set" varname="SCORE">100</setvar></respcondition></resprocessing>'
            f'</item>'
        )

    assessment_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<questestinterop xmlns="http://www.imsglobal.org/xsd/ims_qtiasiv1p2">\n'
        f'  <assessment ident="{html.escape(qid)}" title="{title}">\n'
        '    <qtimetadata><qtimetadatafield><fieldlabel>cc_maxattempts</fieldlabel><fieldentry>1</fieldentry></qtimetadatafield></qtimetadata>\n'
        '    <section ident="root_section">\n'
        f'      {"".join(items_xml)}\n'
        '    </section>\n'
        '  </assessment>\n'
        '</questestinterop>\n'
    )
    manifest_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<manifest identifier="copytrap_manifest" '
        'xmlns="http://www.imsglobal.org/xsd/imsccv1p1/imscp_v1p1" '
        'xmlns:imsmd="http://www.imsglobal.org/xsd/imsmd_v1p2">\n'
        '  <organizations/>\n'
        '  <resources>\n'
        f'    <resource identifier="{html.escape(qid)}_res" type="imsqti_xmlv1p2">\n'
        f'      <file href="{html.escape(qid)}.xml"/>\n'
        '    </resource>\n'
        '  </resources>\n'
        '</manifest>\n'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("imsmanifest.xml", manifest_xml.encode("utf-8"))
        zf.writestr(f"{qid}.xml", assessment_xml.encode("utf-8"))
    return buf.getvalue()
