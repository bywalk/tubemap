#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
TubeMap Travel - Automated Data, Collector & Frontend Logic Verification Suite
=============================================================================
GitHub Actions(weekly_crawler / compile_contributions / ci_test) 및 로컬에서
배포 전 데이터 무결성, JS 문법, 수집기 오매칭 방지, localStorage 마이그레이션을
자동으로 검증합니다. 하나라도 실패하면 exit(1)로 푸시/배포를 차단합니다.
=============================================================================
"""

import os
import re
import sys
import json
import shutil
import subprocess
from datetime import datetime

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "scripts"))

JS_FILES = [
    "js/data/videos_recent.js",
    "js/data/videos_archive.js",
    "js/store.js",
    "js/map.js",
    "js/ui.js",
    "js/app.js",
]


def run_js(script: str) -> str:
    """Node.js (CI/Linux/macOS) 또는 macOS osascript(JXA)로 JS 코드 실행"""
    node_bin = shutil.which("node")
    if node_bin:
        proc = subprocess.run(
            [node_bin, "-e", script],
            capture_output=True,
            text=True,
            cwd=ROOT_DIR,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Node.js execution failed:\n{proc.stderr or proc.stdout}")
        return proc.stdout.strip()

    osa_bin = shutil.which("osascript")
    if osa_bin:
        # JXA wrapper providing minimal fs.readFileSync shim
        jxa = (
            "ObjC.import('Foundation');\n"
            "const fs = {\n"
            "  readFileSync: (p) => {\n"
            "    const abs = p.startsWith('/') ? p : " + json.dumps(ROOT_DIR + "/") + " + p;\n"
            "    const ns = $.NSString.stringWithContentsOfFileEncodingError(abs, $.NSUTF8StringEncoding, null);\n"
            "    if (!ns || ns.isNil()) throw new Error('Cannot read file: ' + abs);\n"
            "    return ns.js;\n"
            "  }\n"
            "};\n"
            "const __out = [];\n"
            "const console = { log: (...a) => __out.push(a.join(' ')), error: (...a) => __out.push(a.join(' ')), warn: () => {} };\n"
            + script
            + "\n__out.join('\\n');\n"
        )
        proc = subprocess.run([osa_bin, "-l", "JavaScript", "-e", jxa], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"osascript JS execution failed:\n{proc.stderr or proc.stdout}")
        return proc.stdout.strip()

    raise RuntimeError("Neither node nor osascript is available to verify JS files.")


def test_json_configs():
    print("[1/5] JSON 설정 파일 검증 (channels.json, destinations.json)...")
    ch_path = os.path.join(ROOT_DIR, "channels.json")
    dest_path = os.path.join(ROOT_DIR, "destinations.json")

    with open(ch_path, "r", encoding="utf-8") as f:
        channels = json.load(f)
    assert isinstance(channels, list) and len(channels) >= 100, f"채널 수 비정상: {len(channels)}"

    bad_ws = [c["name"] for c in channels if c.get("name", "") != c.get("name", "").strip()]
    assert not bad_ws, f"channels.json 앞뒤 공백 채널명 발견: {bad_ws[:5]}"

    with open(dest_path, "r", encoding="utf-8") as f:
        dests = json.load(f)
    assert isinstance(dests, dict) and len(dests) >= 200, f"여행지 사전 수 비정상: {len(dests)}"

    # 과거 오매칭 유발 금지 키가 다시 들어오지 않았는지 확인
    forbidden_generic = {"중앙시장", "왕궁", "소주", "이란", "사천"}
    leaked = forbidden_generic.intersection(dests.keys())
    assert not leaked, f"오매칭 유발 범용 키가 destinations.json에 존재합니다: {leaked}"

    for k, v in dests.items():
        assert isinstance(v.get("lat"), (int, float)) and -90 <= v["lat"] <= 90, f"잘못된 위도: {k} -> {v}"
        assert isinstance(v.get("lng"), (int, float)) and -180 <= v["lng"] <= 180, f"잘못된 경도: {k} -> {v}"

    print(f"   ✅ channels.json ({len(channels)}개), destinations.json ({len(dests)}개) 통과")


def test_js_syntax_and_dataset_integrity():
    print("[2/5] JS 전체 문법 및 RECENT_VIDEOS 데이터 무결성 검증...")
    js_check = """
const nodeFs = typeof require === 'function' ? require('fs') : fs;
const files = """ + json.dumps(JS_FILES) + """;
for (const f of files) {
  const code = nodeFs.readFileSync(f, 'utf8');
  try {
    new Function(code);
  } catch (e) {
    throw new Error('Syntax error in ' + f + ': ' + e.message);
  }
}

const recentCode = nodeFs.readFileSync('js/data/videos_recent.js', 'utf8');
const vids = new Function(recentCode + '\\nreturn RECENT_VIDEOS;')();
if (!Array.isArray(vids)) throw new Error('RECENT_VIDEOS is not an array');
if (vids.length < 1000) throw new Error('RECENT_VIDEOS count unexpectedly low: ' + vids.length);

const seenIds = new Set();
const errors = [];
const dateRe = /^\\d{4}-\\d{2}-\\d{2}$/;
const ytRe = /^[A-Za-z0-9_-]{11}$/;

for (let i = 0; i < vids.length; i++) {
  const v = vids[i];
  if (!v || typeof v !== 'object') { errors.push('Non-object at ' + i); continue; }
  if (!v.id || seenIds.has(v.id)) errors.push('Missing/duplicate id at ' + i + ': ' + v.id);
  seenIds.add(v.id);
  if (!v.creator || !v.creator.trim()) errors.push('Empty creator: ' + v.id);
  if (!v.youtubeId || !ytRe.test(v.youtubeId)) errors.push('Bad youtubeId: ' + v.id + ' -> ' + v.youtubeId);
  if (!v.title || !v.title.trim()) errors.push('Empty title: ' + v.id);
  if (v.title && v.title.includes('\\\\\\\\')) errors.push('Backslash-corrupted title: ' + v.id + ' -> ' + v.title.slice(0, 40));
  if (!v.country || !v.city || !v.locationName) errors.push('Missing location fields: ' + v.id);
  if (typeof v.lat !== 'number' || isNaN(v.lat) || v.lat < -90 || v.lat > 90) errors.push('Bad lat: ' + v.id + ' -> ' + v.lat);
  if (typeof v.lng !== 'number' || isNaN(v.lng) || v.lng < -180 || v.lng > 180) errors.push('Bad lng: ' + v.id + ' -> ' + v.lng);
  if (!v.publishedAt || !dateRe.test(v.publishedAt)) errors.push('Bad publishedAt: ' + v.id + ' -> ' + v.publishedAt);
  if (!Array.isArray(v.tags)) errors.push('tags not array: ' + v.id);
}

if (errors.length > 0) {
  throw new Error('Dataset integrity failed (' + errors.length + ' issues):\\n' + errors.slice(0, 15).join('\\n'));
}

const creators = new Set(vids.map(v => v.creator));
const dates = vids.map(v => v.publishedAt).sort();
console.log(JSON.stringify({
  total: vids.length,
  creators: creators.size,
  minDate: dates[0],
  maxDate: dates[dates.length - 1]
}));
"""
    out = run_js(js_check)
    summary = json.loads(out.splitlines()[-1])
    print(
        f"   ✅ JS 6개 파일 문법 & 데이터 {summary['total']}건 ({summary['creators']}명, "
        f"{summary['minDate']} ~ {summary['maxDate']}) 무결성 통과"
    )
    return summary


def test_build_data_roundtrip():
    print("[3/5] scripts/build_data.py 파싱/직렬화 무손실 왕복 테스트...")
    from build_data import extract_video_entries_from_js, format_js_file

    recent_path = os.path.join(ROOT_DIR, "js", "data", "videos_recent.js")
    with open(recent_path, "r", encoding="utf-8") as f:
        orig = extract_video_entries_from_js(f.read())

    # 따옴표·백슬래시 엣지 케이스 포함 샘플 + 전체 데이터 왕복 검증
    edge_entry = {
        "id": "test-quote-edge",
        "creator": "테스트",
        "youtubeId": "dQw4w9WgXcQ",
        "title": '"역대급" \'따옴표\' 테스트 \\ 슬래시',
        "channel": "테스트",
        "country": "일본",
        "city": "도쿄",
        "locationName": "도쿄 주요 명소",
        "lat": 35.6762,
        "lng": 139.6503,
        "tags": ["도쿄", "일본"],
        "tip": '"강력 추천" 맛집',
        "publishedAt": datetime.now().strftime("%Y-%m-%d"),
        "description": '"역대급" \'따옴표\' 테스트',
        "highlights": [],
    }
    rt_edge = extract_video_entries_from_js(format_js_file([edge_entry]))
    assert len(rt_edge) == 1 and rt_edge[0]["title"] == edge_entry["title"], (
        f"엣지 케이스 제목 손상: {rt_edge}"
    )

    rt_all = extract_video_entries_from_js(format_js_file(orig))
    assert len(orig) == len(rt_all), f"왕복 개수 불일치: {len(orig)} vs {len(rt_all)}"
    for a, b in zip(orig, rt_all):
        assert a["title"] == b["title"], f"제목 불일치 ({a['id']}): {a['title']} != {b['title']}"
        assert a["lat"] == b["lat"] and a["lng"] == b["lng"], f"좌표 불일치 ({a['id']})"

    print(f"   ✅ {len(rt_all)}건 전체 + 따옴표 엣지 케이스 왕복 무손실 통과")


def test_collector_rules():
    print("[4/5] collector.py 오매칭 차단 및 정매칭 회귀 테스트...")
    import collector

    # 외부 API 호출 차단 (순수 사전/규칙 검증)
    collector.extract_with_gemini_api = lambda *a, **k: None

    cases = [
        # (제목, 크리에이터, 기대 도시 or None)
        ("광고❌코덕 이시안이 탈탈 털어온 청담 키츠 샵 꿀팁💄", "최종시안", None),
        ("2026년.ver 새로워진 이시안 파우치 공개✨", "최종시안", None),
        ("20분만에 완판(?) 해버린 플리마켓 브이로그~", "areumsongee아름송이", None),
        ("포장마차에서 혼자 소주 한잔이면 행복하다", "엄비umbi", None),
        ("개백수에게 번아웃이란..ㅎ", "전지영", None),
        ("AI가 짜준 웰니스 루틴 그대로 살아보기", "양지민", None),
        ("feat. 이니스프리 비타민C 세럼 마켓✨", "프리따 PRETTA", None),
        ("다낭성난소증후군 위고비 솔직 후기", "김옥두 OkDo", None),
        ("잘 사고 잘 쓰고 있는 대만족템", "윤요기 YUNYOGI", None),
        ("미혼여성의 관리의 날 속눈썹연장, 브라질리언 레이저", "김무비 MOVIEKIM", None),
        ("브이로그 | 뮤지컬 시카고, 계모임, 우정닭발", "상희sanghui", None),
        ("드디어 프로포즈라는 걸 받아 본 태국 여사친", "Joe튜브", None),
        ("늦가을 집순이 브이로그 결국 사고치는 일상", "아침엔봄", None),
        ("[페이우X세이영] 하객룩 데이트룩", "세이영Sayyoung", None),
        ("vlog | 일상 | 집밥 | 결혼식 | 페스티벌", "우나 woo na", None),
        # 올바른 도시로 보정되어야 하는 케이스
        ("VLOG 나 혼자 강릉여행 (ft.중앙시장, 초당순두부)", "현주zip", "강릉"),
        ("속초여행 vlog 속초중앙시장 찐맛집", "뱅이 Bang2tube", "속초"),
        ("발리 여행 브이로그 우붓 왕궁, 마켓", "가요마요 gayomayo", "발리"),
        ("Sydney EP.3｜로컬 시드니 탐방! (라페루즈)", "스몰해피띵즈", "시드니"),
        # 실제 여행지 정매칭 회귀 테스트
        ("중국 시안 여행 브이로그 병마용 회족거리", "빠니보틀", "시안"),
        ("페루 리마 여행 맛집 투어", "곽튜브", "리마"),
        ("대만 이란 여행 항아리 닭", "하말넘많", "이란"),
        ("프랑스 니스 해변 여행 브이로그", "원지의 하루", "니스"),
        ("베트남 사파 여행 2박3일", "잠티 JamTi", "사파"),
        ("모로코 페스 메디나 가죽 염색장 투어", "채코제", "페스"),
        ("다낭 3박4일 자유여행 한시장 맛집", "몽키트래블", "다낭"),
    ]

    for title, creator, expected in cases:
        res = collector.analyze_video_location(title, title, creator)
        got = res["city"] if res else None
        assert got == expected, f"매칭 오류 [{creator}] '{title}' -> got={got}, expected={expected}"

    # "1년 전" 필터 경계 테스트 (365일은 제외되어야 함)
    days_1yr, _ = collector.parse_relative_time("1년 전")
    days_11mo, _ = collector.parse_relative_time("11개월 전")
    assert days_1yr >= collector.MAX_VIDEO_AGE_DAYS, f"1년 전 days_ago 비정상: {days_1yr}"
    assert days_11mo < collector.MAX_VIDEO_AGE_DAYS, f"11개월 전 days_ago 비정상: {days_11mo}"

    print(f"   ✅ 오매칭 차단/정매칭 {len(cases)}개 케이스 & 1년 미만 경계 테스트 통과")


def test_store_delta_migration():
    print("[5/5] js/store.js Delta localStorage 마이그레이션 & 용량 테스트...")
    js_test = """
const nodeFs = typeof require === 'function' ? require('fs') : fs;
const recentCode = nodeFs.readFileSync('js/data/videos_recent.js', 'utf8');
const storeCode = nodeFs.readFileSync('js/store.js', 'utf8');

const storage = {
  tubemap_travel_videos_k_creators_v8: JSON.stringify([
    { id: 'custom-999', youtubeId: 'dQw4w9WgXcQ', creator: '나', title: '나만의 스팟', country: '일본', city: '도쿄', locationName: '시부야', lat: 35.65, lng: 139.70, bookmarked: true },
    { id: 'auto-NaHItMt05IE', youtubeId: 'NaHItMt05IE', bookmarked: true }
  ]),
  tubemap_travel_videos_k_creators_v7: 'LEGACY_HUGE_DATA_V7',
  tubemap_travel_videos_k_creators_v6: 'LEGACY_HUGE_DATA_V6'
};
const mockLS = {
  getItem: k => (Object.prototype.hasOwnProperty.call(storage, k) ? storage[k] : null),
  setItem: (k, v) => { storage[k] = String(v); },
  removeItem: k => { delete storage[k]; }
};
const mockDoc = { getElementById: () => null, documentElement: { setAttribute: () => {} } };
const runner = new Function(
  'localStorage', 'document', 'window',
  recentCode + '\\n' + storeCode + `
  loadInitialData();
  const deltaRaw = localStorage.getItem(USER_STATE_KEY) || '';
  const remainingLegacy = LEGACY_STORAGE_KEYS.filter(k => localStorage.getItem(k) !== null);
  return {
    total: travelVideos.length,
    customCount: travelVideos.filter(isCustomVideo).length,
    bookmarkedCount: travelVideos.filter(v => v.bookmarked).length,
    remainingLegacy,
    deltaBytes: deltaRaw.length
  };
`
);
const res = runner(mockLS, mockDoc, {});
if (res.remainingLegacy.length > 0) throw new Error('Legacy keys not cleaned: ' + res.remainingLegacy);
if (res.customCount !== 1) throw new Error('Custom video lost during migration');
if (res.bookmarkedCount < 1) throw new Error('Bookmark lost during migration');
if (res.deltaBytes > 10000) throw new Error('Delta storage unexpectedly large: ' + res.deltaBytes);
console.log(JSON.stringify(res));
"""
    out = run_js(js_test)
    res = json.loads(out.splitlines()[-1])
    print(
        f"   ✅ 구 키 완전 정리, 사용자 찜/커스텀 보존, 저장 용량 {res['deltaBytes']} bytes 통과"
    )


def main():
    print("=" * 70)
    print("🧪 TubeMap Travel 자동 검증 테스트 스위트 시작")
    print("=" * 70)
    test_json_configs()
    summary = test_js_syntax_and_dataset_integrity()
    test_build_data_roundtrip()
    test_collector_rules()
    test_store_delta_migration()
    print("=" * 70)
    print(f"🎉 ALL CHECKS PASSED! (총 {summary['total']}곳 / {summary['creators']}명 크리에이터)")
    print("=" * 70)


if __name__ == "__main__":
    main()
