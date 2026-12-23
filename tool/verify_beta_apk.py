"""Inspect the signed distributable without embedding signing credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import zipfile

from inline_tflite_weights import external_buffers

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--apk', type=Path, required=True)
parser.add_argument('--certificate', type=Path, required=True)
parser.add_argument('--badging', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--lan', action='store_true', help='Record the LAN release build arguments instead of offline beta arguments')
parser.add_argument('--pubspec', type=Path, default=Path(__file__).resolve().parents[1] / 'pubspec.yaml',
                    help='The APK must carry exactly the version declared here')
args = parser.parse_args()

def pubspec_version(path):
    """(versionName, versionCode) from `version: 0.1.0-beta.1+9`."""
    match = re.search(r'^version:\s*([^+\s]+)\+(\d+)\s*$', path.read_text(encoding='utf-8'), re.M)
    assert match, f'{path} has no version: <name>+<code> line'
    return match[1], int(match[2])

def read_text(path):
    raw = path.read_bytes()
    return raw.decode('utf-16' if raw.startswith(b'\xff\xfe') else 'utf-8-sig')

certificate = read_text(args.certificate)
assert 'CN=Android Debug' not in certificate, 'Distribution must not use Android Debug'
fingerprint = re.search(r'Signer #1 certificate SHA-256 digest: ([a-f0-9]{64})', certificate).group(1)
badging = read_text(args.badging)
package = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", badging)
assert package and package[1] == 'kz.navisense.app'
version_name, version_code = pubspec_version(args.pubspec)
assert (package[3], int(package[2])) == (version_name, version_code), (
    f'APK is {package[3]}+{package[2]}, pubspec.yaml says {version_name}+{version_code}')
assert "sdkVersion:'26'" in badging and "targetSdkVersion:'36'" in badging
assets_root = 'assets/flutter_assets/assets/models/'
hashes = {}
elf = []
absolute_paths = []
with zipfile.ZipFile(args.apk) as apk:
    names = set(apk.namelist())
    config = json.loads(apk.read(assets_root + 'openwakeword/config.json'))
    assert config['selected_variant'] == 'synth-v2' and config['selected_epoch'] == 0
    assert json.loads(apk.read(assets_root + 'openwakeword/threshold.json'))['threshold'] == .88
    for name, expected in {**config['frontend_sha256'], 'hey_navi.onnx': config['model_sha256']}.items():
        actual = hashlib.sha256(apk.read(assets_root + 'openwakeword/' + name)).hexdigest()
        assert actual == expected, name
        hashes[name] = actual
    yolo = apk.read(assets_root + 'yolo11n_rod.tflite')
    assert hashlib.sha256(yolo).digest() == hashlib.sha256(Path('assets/models/yolo11n_rod.tflite').read_bytes()).digest()
    assert external_buffers(yolo) == 0, 'Android cannot run this model: see tool/inline_tflite_weights.py'
    hashes['yolo11n_rod.tflite'] = hashlib.sha256(yolo).hexdigest()
    # The GPU engine's model and its known answer (tool/gpu_check_asset.py).
    for name in ('yolo11n_rod_float.tflite', 'yolo11n_rod_float_check.bin'):
        data = apk.read(assets_root + name)
        assert data == Path('assets/models/' + name).read_bytes(), name
        assert not name.endswith('.tflite') or external_buffers(data) == 0, name
        hashes[name] = hashlib.sha256(data).hexdigest()
    manifest = json.loads(apk.read('assets/vosk-model-small-ru-0.22/manifest.json'))
    for name, expected in manifest['files'].items():
        assert hashlib.sha256(apk.read('assets/vosk-model-small-ru-0.22/' + name)).hexdigest() == expected, name
    abis = sorted({name.split('/')[1] for name in names if name.startswith('lib/') and name.endswith('.so')})
    assert abis == ['arm64-v8a']
    for name in sorted(names):
        if name.startswith('lib/') and name.endswith('.so'):
            data = apk.read(name)
            assert data[:6] == b'\x7fELF\x02\x01'
            assert struct.unpack_from('<H', data, 18)[0] == 183, name
            start = struct.unpack_from('<Q', data, 32)[0]
            size, count = struct.unpack_from('<HH', data, 54)
            aligns = [struct.unpack_from('<Q', data, start + i*size + 48)[0]
                      for i in range(count) if struct.unpack_from('<I', data, start+i*size)[0] == 1]
            elf.append({'library': name, 'load_segment_alignment': aligns})
        if name.startswith('assets/flutter_assets/') and name.endswith(('.json', '.yaml', '.env')):
            data = apk.read(name)
            if len(data) < 1024*1024:
                text = data.decode('utf-8', errors='ignore')
                if re.search(r'\b[A-Za-z]:[\\/]|/(?:Users|home)/', text):
                    absolute_paths.append(name)
    assert not absolute_paths, absolute_paths
    assert any(x['library'].endswith('/libonnxruntime.so') for x in elf)
    # FixVoskTask in android/app/build.gradle.kts: the original file crashes the app.
    vosk = hashlib.sha256(apk.read('lib/arm64-v8a/libvosk.so')).hexdigest()
    assert vosk == '0a92122320ccdf9beefef13df818e89a712b3682687929464a14e43631562b6f', 'libvosk.so without the crash fix'
    hashes['libvosk.so'] = vosk
    assert any(x['library'].endswith('/libonnxruntime4j_jni.so') for x in elf)
result = {'application_id': package[1], 'version_code': int(package[2]), 'version_name': package[3],
          'min_sdk': 26, 'target_sdk': 36, 'abis': abis, 'apk_bytes': args.apk.stat().st_size,
          'apk_sha256': hashlib.sha256(args.apk.read_bytes()).hexdigest(), 'certificate_sha256': fingerprint,
          'entrypoint_build_argument': 'lib/main.dart', 'features': {'OFFLINE_ONLY': not args.lan, 'OWW_ENABLED': True,
          'OWW_ACTIONS_ENABLED': True, 'VOSK_ACTIONS_ENABLED': False, 'VOSK_DIAGNOSTICS_ENABLED': False},
          'packaged_models_verified': hashes, 'vosk_manifest_files_verified': len(manifest['files']),
          'runtime_configuration_absolute_paths': absolute_paths, 'native_libraries': elf,
          'all_native_load_segments_16k_aligned': all(all(a >= 16384 for a in x['load_segment_alignment']) for x in elf)}
if args.lan:
    result['features']['SERVER_DETECTION'] = False
args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
(args.apk.parent / 'SHA256SUMS.txt').write_text(result['apk_sha256'] + '  ' + args.apk.name + '\n', encoding='ascii')
print(json.dumps({k: result[k] for k in ['version_name', 'version_code', 'apk_sha256', 'certificate_sha256']}))
