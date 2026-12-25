#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2026 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from extract_utils.file import File
from extract_utils.fixups_blob import (
    blob_fixup,
    blob_fixups_user_type,
)
from extract_utils.fixups_lib import (
    lib_fixups,
    lib_fixups_user_type,
)
from extract_utils.main import (
    ExtractUtils,
    ExtractUtilsModule,
)

ALGOUP = 'system/lib64/libcamera_algoup_jni.xiaomi.so'

namespace_imports = [
    'device/xiaomi/alioth-miuicamera',
]


def lib_fixup_system_suffix(lib: str, partition: str, *args, **kwargs):
    return f'{lib}_{partition}' if partition == 'system' else None


def lib_fixup_audiofoundation(lib: str, partition: str, *args, **kwargs):
    # The system module keeps the libaudiofoundation.so SONAME and uses audio AIDL V6.
    return f'{lib}_system' if partition == 'system_ext' else None


def fix_algoup_window(ctx, file, file_path, *args, **kwargs):
    # Only the verified arm64 getANativeWindow() in alioth V816.0.5.0.
    # Check the whole function, since patchelf preserves the GNU build ID
    # and the old extraction recipe already changed a vtable index.
    with open(file_path, 'r+b') as lib:
        if lib.read(6) != b'\x7fELF\x02\x01':
            raise ValueError('Expected ELF64 little endian')
        lib.seek(0x12)
        if lib.read(2) != b'\xb7\x00':
            raise ValueError('Expected AArch64')
        lib.seek(0x8020)
        digest = sha256(lib.read(0x2f8)).hexdigest()
        if digest in {
            '87bd522e006f52324efef9a390e53eb57d1adb07bba26b4c02ff89fd8315157a',
            '31e1659a7c810a1c54d0fb419b6740253e6d70e1a4a247324a798705c19de2a8',
        }:
            return
        if digest not in {
            '8ee26dd1e3b3833acfee259a8c1fd4410a52e3f54e5b1fb185e8873523971dd0',  # stock
            '553d292e42df2b6f498d2308b982f5d223cc551d1890991704fb1aa96a3a99c7',  # previous fixup
        }:
            raise ValueError(f'Unknown alioth getANativeWindow: {digest}')

        # x8 = non-null Surface*. Use the same +16 conversion as 0x82a8.
        # Call native_window_api_connect(window, NATIVE_WINDOW_API_CPU)
        # instead of indexing the private libgui vtable. The framework
        # supplies the listener. Keep the existing JNI and Surface cleanup.
        lib.seek(0x8190)
        lib.write(bytes.fromhex(
            'ff7f00a9'  # stp xzr, xzr, [sp]  (empty listener references)
            '00410091'  # add x0, x8, #16
            'a1018052'  # mov w1, #13         (NATIVE_WINDOW_API_CONNECT)
            '42008052'  # mov w2, #2          (NATIVE_WINDOW_API_CPU)
            '084c40f9'  # ldr x8, [x0, #152]  (ANativeWindow::perform)
            '00013fd6'  # blr x8
            '3a000014'  # b 0x8290            (DeleteGlobalRef)
        ))


lib_fixups: lib_fixups_user_type = {
    **lib_fixups,
    'libaudiofoundation': lib_fixup_audiofoundation,
    'vendor.xiaomi.hardware.campostproc@1.0': lib_fixup_system_suffix,
}

blob_fixups: blob_fixups_user_type = {
    ALGOUP: blob_fixup()
        .call(fix_algoup_window, need_tmp_dir=False)
        .add_needed('libgui_shim_miuicamera.so'),
    'system/lib64/libcamera_mianode_jni.xiaomi.so': blob_fixup()
        .add_needed('libgui_shim_miuicamera.so'),
    'system/lib64/libmicampostproc_client.so': blob_fixup()
        .remove_needed('libhidltransport.so'),
    'system/priv-app/MiuiCamera/MiuiCamera.apk': blob_fixup()
        .apktool_patch('patches'),
}

module = ExtractUtilsModule(
    'alioth-miuicamera',
    'xiaomi',
    device_rel_path='device/xiaomi/alioth-miuicamera',
    blob_fixups=blob_fixups,
    lib_fixups=lib_fixups,
    namespace_imports=namespace_imports,
)


def fix_existing_camera():
    """Reuse the extraction fixup without a dump, vendor cleanup or makefile generation."""
    target = Path(module.vendor_path) / 'proprietary' / ALGOUP
    if target.is_symlink() or not target.is_file():
        raise ValueError(f'Expected a regular extracted library at {target}')

    original = target.read_bytes()
    with TemporaryDirectory(dir=target.parent) as directory:
        staged = Path(directory) / target.name
        staged.write_bytes(original)
        module.fixup_module_file(File(ALGOUP), str(staged))
        result = staged.read_bytes()
        if result == original:
            print(f'{target.name}: already patched')
        else:
            staged.chmod(target.stat().st_mode & 0o777)
            if target.is_symlink() or target.read_bytes() != original:
                raise ValueError(f'File changed while patching: {target}')
            staged.replace(target)
            print(f'{target.name}: patched')
        print(f'SHA-256: {sha256(result).hexdigest()}')


if __name__ == '__main__':
    if sys.argv[1:] == ['--fix-camera']:
        try:
            fix_existing_camera()
        except (OSError, ValueError) as error:
            sys.exit(f'MIUI Camera: {error}')
    else:
        if sys.argv[1:] in (['--help'], ['-h']):
            print('  --fix-camera  Fix the existing alioth camera library only. Use alone.')
        utils = ExtractUtils.device(module)
        utils.run()
