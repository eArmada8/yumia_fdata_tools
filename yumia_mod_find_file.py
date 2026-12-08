# This script will read root.rdb, root.rdx and the corresponding .fdata file to
# extract a file from the .fdata file.  Run in the /Atelier Yumia/Motor/ folder.
# It will ask for the filenames of the files (just the hash, not the extension).
#
# GitHub eArmada8/yumia_fdata_tools

try:
    import struct, base64, json, zlib, glob, os, sys
except ModuleNotFoundError as e:
    print("Python module missing! {}".format(e.msg))
    input("Press Enter to abort.")
    raise   

# Currently combines all the lang files, so duplicates will not be detected
def parse_lang_files (lang_code):
    lang_files = glob.glob('*{}.lang'.format(lang_code))
    locators = {}
    for lang_file in lang_files:
        # Use originals if they are available
        lang_file = lang_file + '.original' if os.path.exists(lang_file + '.original') else lang_file
        with open(lang_file, 'rb') as f:
            f.seek(0,2)
            eof = f.tell()
            f.seek(0)
            while f.tell() < eof:
                name_hash, offset, size = struct.unpack("<3I", f.read(12))
                locators[name_hash] = {'offset': offset, 'size': size}
    return locators

def find_file_metadata_in_rdb (target_filehash, rdb_file = 'root.rdb'):
    def read_variable_size_int(f):
        dword1, = struct.unpack("<I", f.read(4))
        if dword1 & 0x80000000:
            dword2, = struct.unpack("<I", f.read(4))
            return ((dword1 & 0x7FFFFFFF) << 32) + dword2
        else:
            return dword1
    idrk_header_size = 0x30
    r_metadata = b''
    location_record = {'skip': True}
    with open(rdb_file, 'rb') as f:
        magic = f.read(8)
        assert magic == b'_DRK0000'
        header_size, version, num_files, namefile_hash = struct.unpack("<4I", f.read(16))
        file_folder = f.read(header_size - f.tell()).rstrip(b'\x00').decode()
        for _ in range(num_files):
            start = f.tell()
            magic = f.read(8)
            assert magic == b'IDRK0000'
            entry_size, payload_size, file_size = struct.unpack("<3Q", f.read(24))
            param_data_size, file_hash, tkid, flags = struct.unpack("<4I", f.read(16))
            if not file_hash == target_filehash:
                if not (entry_size % 4 == 0):
                    f.seek(start + entry_size + 4 - (entry_size % 4))
                else:
                    f.seek(start + entry_size)
            else:
                r_metadata = f.read(entry_size - (payload_size + idrk_header_size))
                if ((flags >> 16) & 0xF == 2) and (payload_size >= 13):
                    location_record['kind'], location_record['flags'] = struct.unpack("<2B", f.read(2))
                    bits_set = [location_record['flags'] & 1, location_record['flags'] & 2,
                        location_record['flags'] & 4, location_record['flags'] & 8]
                    location_record['offset'] = read_variable_size_int(f)
                    location_record['size'] = read_variable_size_int(f)
                    if bits_set[0]:
                        location_record['container'], = struct.unpack("<H", f.read(2))
                    if bits_set[1]:
                        location_record['subcontainer'], = struct.unpack("<B", f.read(1))
                    if bits_set[2]:
                        location_record['rdx_index'], = struct.unpack("<H", f.read(2))
                    location_record['loose_file'] = True if bits_set[3] else False
                    location_record['skip'] = False
                break
    return(param_data_size, tkid, payload_size, location_record, r_metadata, file_folder)

def find_fdata_file (fdata_index, rdx_file = 'root.rdx'):
    with open(rdx_file, 'rb') as f:
        f.seek(0,2)
        eof = f.tell()
        f.seek(0)
        success = False
        while f.tell() < eof:
            marker, root_folder, sub_folder, fdata_hash = struct.unpack("<H2BI", f.read(8))
            if marker == fdata_index:
                success = True
                break
    if not success:
        return("")
    else:
        return('0x{}.fdata'.format(str(hex(fdata_hash))[2:].zfill(8)))

def find_file_metadata_in_fdata(fdata_filename, target_filehash, location_record, file_folder):
    offset = location_record['offset'] if location_record['loose_file'] == False else 0
    fdata_files = glob.glob('{}**/{}'.format(file_folder if location_record['loose_file'] == True
        else '', fdata_filename), recursive = True)
    if len(fdata_filename) > 0 and len(fdata_files) > 0:
        if len(fdata_files) > 1:
            print("More than one copy of container {} found!  Please select an option:".format(fdata_filename))
            for i in range(len(fdata_files)):
                print("{}. {}".format(i+1, fdata_files[i]))
            input_ = -1
            while input_ == -1:
                raw_input = input("Type in the number of the file you would like to use: ")
                if raw_input.isnumeric() and int(raw_input) in range(1, len(fdata_files)+1):
                    input_ = int(raw_input) - 1
            fdata_file = fdata_files[input_]
            try:
                lang_code = os.path.dirname(fdata_file).replace('\\','/').split('/')[-1]
                if lang_code != '':
                    lang_updates = parse_lang_files(lang_code)
                    offset = lang_updates[target_filehash]['offset']
            except KeyError:
                pass # Try the original offset
        else:
            fdata_file = fdata_files[0]
    else:
        print("Warning, container {} not found!  Metadata will be empty.".format(fdata_filename))
        return(b'')
    with open(fdata_file, 'rb') as f:
        f.seek(offset)
        magic = f.read(8)
        assert magic == b'IDRK0000'
        entry_size, cmp_size, unc_size = struct.unpack("<3Q", f.read(24))
        param_data_size, filehash, filetkid, flags = struct.unpack("<4I", f.read(16))
        f_metadata = f.read(entry_size - cmp_size - 0x30)
        return(f_metadata)


def read_fdata_file (fdata_filename, target_filehash, location_record, file_folder):
    # decrypt_type3_payload() written by Claude AI
    def decrypt_type3_payload (payload, name_hash, tkid_hash, unc_size):
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except ModuleNotFoundError as e:
            print("Python module missing! {}".format(e.msg))
            print("Cannot decrypt file {}, skipping.".format(hex(name_hash)))
            return(b'')
        if len(payload) < 32 or (len(payload) - 16) % 16:
            return(b'')
        iv = payload[:16]
        iv_dw1, iv_dw2 = struct.unpack_from("<2I", iv, 4)
        key = struct.pack("<4I", iv_dw2 ^ 0x25544EF3, name_hash ^ 0x5FAD6629,
                                 tkid_hash ^ 0xCF99643A, iv_dw1 ^ 0xBA2F39D5)
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        data = dec.update(payload[16:]) + dec.finalize()
        pad = data[-1]
        if not (1 <= pad <= 16 and data[-pad:] == bytes([pad]) * pad and len(data) - pad == unc_size):
            return(b'') # Return b'' if the decoding failed - this might be byte flipped zlib chunked format instead ??
        return(data[:-pad])
    #Thank you to github/eterniti for extensions
    tkid_vals = { 0x0bd05b27: "mit" , 0x0d34474d: "srst", 0x17614af5: "g1mx", 0x1fdcaa40: "kidstask", 0x20a6a0bb: "kidsobjdb",\
        0x27bc54b7: "rigbin", 0x4d0102ac: "g1em", 0x4f16d0ef: "kts", 0x5153729b: "mtl", 0x54738c76: "g1co", 0x5599aa51: "kscl",\
        0x563bdef1: "g1m", 0x56d8deda: "sid", 0x5c3e543c: "swg", 0x6fa91671: "g1a", 0x757347e0: "bpo", 0x786dcd84: "g1n",\
        0x79c724c2: "g1p", 0x7bcd279f: "g1s", 0x9cb3a4b6: "oidex", 0xa027e46b: "mov", 0xa8d88566: "g1cox", 0xafbec60c: "g1t",\
        0xb097d41f: "g1e", 0xb0a14534: "sgcbin", 0xb1630f51: "kidsrender", 0xbbd39f2d: "srsa", 0xbbf9b49d: "grp", 0xbe144b78: "ktid",\
        0xbf6b52c7: "name", 0xd7f47fb1: "efpl", 0xdbcb74a9: "oid", 0xf20de437: "texinfo", 0x1ab40ae8: "oid", 0x56efe45c: "grp",\
        0xe6a3c3bb: "oidex", 0x8e39aa37: "ktid", 0xb340861a: "mtl", 0xed410290: "kts", 0x82945a44: "lsqtree", 0xf13845ef: "sclshape",\
        0x5b2970fc: "ktf2", 0x32ac9403: "g1fpose", 0x133d2c3b: "sid", 0x2bcc0c02: "g1frani", 0x6dbd6ea6: "mit", 0x1a6300fd: "g1es",\
        0xad57ebba: "g1t_new"}
    offset = location_record['offset'] if location_record['loose_file'] == False else 0
    fdata_files = glob.glob('{}**/{}'.format(file_folder if location_record['loose_file'] == True
        else '', fdata_filename), recursive = True)
    if len(fdata_filename) > 0 and len(fdata_files) > 0:
        if len(fdata_files) > 1:
            print("More than one copy of container {} found!  Please select an option:".format(fdata_filename))
            for i in range(len(fdata_files)):
                print("{}. {}".format(i+1, fdata_files[i]))
            input_ = -1
            while input_ == -1:
                raw_input = input("Type in the number of the file you would like to use: ")
                if raw_input.isnumeric() and int(raw_input) in range(1, len(fdata_files)+1):
                    input_ = int(raw_input) - 1
            fdata_file = fdata_files[input_]
            try:
                lang_code = os.path.dirname(fdata_file).replace('\\','/').split('/')[-1]
                if lang_code != '':
                    lang_updates = parse_lang_files(lang_code)
                    offset = lang_updates[target_filehash]['offset']
            except KeyError:
                pass # Try the original offset
        else:
            fdata_file = fdata_files[0]
    else:
        print("Warning, container {} not found!  Metadata will be empty.".format(fdata_filename))
        return(b'')
    with open(fdata_file, 'rb') as f:
        f.seek(offset)
        magic = f.read(8)
        assert magic == b'IDRK0000'
        entry_size, cmp_size, unc_size = struct.unpack("<3Q", f.read(24))
        param_data_size, filehash, filetkid, flags = struct.unpack("<4I", f.read(16))
        f_metadata = f.read(entry_size - cmp_size - 0x30)
        cmp_flag = (flags >> 20) & 0x3F
        filename = "0x{0}.{1}".format(str(hex(filehash))[2:].zfill(8),\
            tkid_vals[filetkid] if filetkid in tkid_vals else hex(filetkid))
        if cmp_flag == 0:
            unc_data = f.read(unc_size)
        elif cmp_flag == 3: # Encryption: 16-byte IV followed by AES-128-CBC ciphertext with PKCS7 padding
            unc_data = decrypt_type3_payload (f.read(cmp_size), filehash, filetkid, unc_size)
        else:
            unc_data = bytearray(unc_size)
            unc_offset = 0
            while unc_offset < unc_size:
                if cmp_flag == 1: # FETH Mode
                    zsize, = struct.unpack("<I", f.read(4))
                elif cmp_flag == 4: # Standard Mode (e.g. Atelier Yumia, etc)
                    zsize, unk0 = struct.unpack("<HQ", f.read(10))
                else:
                    print("Unknown compression type: {}  Please report!".format(cmp_flag))
                    print("Skipping file {} in {}.".format(filename, fdata_filename))
                    return(b'', f_metadata, filename)
                data_chunk = zlib.decompress(f.read(zsize))
                unc_data[unc_offset:unc_offset+len(data_chunk)] = data_chunk
                unc_offset += len(data_chunk)
        return(unc_data, f_metadata, filename)

def find_file_via_rdb (target_filehash, rdb_file = 'root.rdb', rdx_file = 'root.rdx'):
    param_data_size, tkid, payload_size, location_record, r_metadata, file_folder = find_file_metadata_in_rdb(
        target_filehash, rdb_file = rdb_file)
    if location_record['skip'] == False and location_record['kind'] == 1:
        if location_record['loose_file'] == True:
            fdata_file = '0x{}.file'.format(str(hex(target_filehash))[2:].zfill(8))
        elif 'rdx_index' in location_record:
            fdata_file = find_fdata_file (location_record['rdx_index'], rdx_file = rdx_file)
        else:
            print("Warning! Skipping file, unknown locator format: {}".format(location_record))
            return({})
        filedata, f_metadata, filename = read_fdata_file (fdata_file, target_filehash, location_record, file_folder)
        if len(f_metadata) == 0:
            print("Metadata not found for target hash {}!".format(hex(target_filehash)))
            return(b'','')
        return(filedata, filename)
    else:
        print("File not found for target hash {} due to missing / incompatible root.rdb entry!".format(hex(target_filehash)))
        return(b'','')

def retrieve_file_via_rdb (target_filehash, rdb_file = 'root.rdb', rdx_file = 'root.rdx'):
    filedata, filename = find_file_via_rdb(target_filehash, rdb_file = rdb_file, rdx_file = rdx_file)
    if len(filedata) > 0:
        with open(filename, 'wb') as f:
            f.write(filedata)

if __name__ == "__main__":
    # Set current directory
    if getattr(sys, 'frozen', False):
        os.chdir(os.path.dirname(sys.executable))
    else:
        os.chdir(os.path.abspath(os.path.dirname(__file__)))

    if os.path.exists('root.rdb.original') and os.path.exists('root.rdx.original'):
        print("Mods detected, will attempt to use original files.")
        rdb_file = 'root.rdb.original'
        rdx_file = 'root.rdx.original'
    else:
        rdb_file = 'root.rdb'
        rdx_file = 'root.rdx'
    target_filehash = -1
    while target_filehash == -1:
        raw_hash = input("What hash are you looking for? [e.g. 0x1234ABCD] ").strip()
        try:
            target_filehash = int(raw_hash, 16)
        except:
            print("Invalid entry!")
    retrieve_file_via_rdb(target_filehash, rdb_file = rdb_file, rdx_file = rdx_file)