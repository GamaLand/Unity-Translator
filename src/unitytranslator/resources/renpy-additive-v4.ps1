# Fixed format-4 additive recipient. Dot-sourced only by the bundled renpy-copy.ps1, which
# holds the shared recipient core, the native grammar checks and the parsed manifest.
# Binds only engine-loaded game inputs (policy renpy-script-inputs-v1), the root game
# executable and the engine files of one Ren'Py runtime family. Never overwrites an
# original file, never claims runtime-generated sidecars and never starts the game
# except through an explicit Play-Translated launch.

# Families whose runtime evidence is recorded for this installer; static families are
# installed only through the explicit pilot route.
$script:RuntimeVerifiedFamilies = @()

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;
public static class RenpyInputsV4 {
  // Copy of RecipientPath.Ambiguous: Add-Type types cannot reference each other in memory.
  static readonly string[] Devices = "CON PRN AUX NUL CONIN$ CONOUT$ COM1 COM2 COM3 COM4 COM5 COM6 COM7 COM8 COM9 COM\u00b9 COM\u00b2 COM\u00b3 LPT1 LPT2 LPT3 LPT4 LPT5 LPT6 LPT7 LPT8 LPT9 LPT\u00b9 LPT\u00b2 LPT\u00b3".Split(' ');
  public static bool Ambiguous(string name) {
    if(string.IsNullOrEmpty(name) || name.Length>255) return true;
    char last=name[name.Length-1];
    if(last=='.' || last==' ' || last=='\u0085' || last=='\u00a0') return true;
    foreach(char c in name) if(c<32 || c=='<' || c=='>' || c=='"' || c=='|' || c=='?' || c=='*') return true;
    int dot=name.IndexOf('.');
    string stem=(dot<0 ? name : name.Substring(0,dot)).TrimEnd(' ');
    // Windows matches device names in ASCII only, so only ASCII letters are upper-cased.
    var upper=new System.Text.StringBuilder(stem.Length);
    foreach(char c in stem) upper.Append(c>='a' && c<='z' ? (char)(c-32) : c);
    return Array.IndexOf(Devices,upper.ToString())>=0;
  }
  public static string Lower(string value) {
    var result=new System.Text.StringBuilder(value.Length);
    foreach(char c in value) result.Append(c>='A' && c<='Z' ? (char)(c+32) : c);
    return result.ToString();
  }
  static bool Ends(string value,string suffix) { return value.EndsWith(suffix,StringComparison.Ordinal); }
  static bool Extension(string name) { string l=Lower(name); return Ends(l,".rpe") || Ends(l,".rpe.py"); }
  // Same roles as renpy_script_inputs.classify; null means ignored.
  public static string Classify(string name,HashSet<string> siblings,bool top) {
    string l=Lower(name);
    if(Ends(l,".rpt")) return "string_table";
    if(Ends(l,"_ren.py") || Ends(l,".rpy") || Ends(l,".rpym")) return "script";
    if(Ends(l,".py")) return "python_module";
    if(Ends(l,".rpyc")) {
      string stem=l.Substring(0,l.Length-5);
      return siblings.Contains(stem+".rpy") || siblings.Contains(stem+"_ren.py") ? null : "compiled_only";
    }
    if(Ends(l,".rpymc")) return siblings.Contains(l.Substring(0,l.Length-6)+".rpym") ? null : "compiled_only";
    if(Ends(l,".rpa")) return "archive";
    if(Ends(l,".rpi")) return "refused_archive";
    if(top && l=="script_version.txt") return "script_version";
    return null;
  }
  // Lines "kind<TAB>relative path": a role, archive, namespace, refuse-extension or refuse-archive.
  public static List<string> Walk(string root,string language,int limit,int maxDepth) {
    var result=new List<string>(); string folded=Lower(language); int count=0;
    foreach(var entry in new DirectoryInfo(root).EnumerateFileSystemInfos())
      if(Extension(entry.Name)) result.Add("refuse-extension\t"+entry.Name);
    foreach(string searchRoot in new string[]{"game","renpy/common"}) {
      var directory=new DirectoryInfo(Path.Combine(root,searchRoot.Replace('/','\\')));
      if(!directory.Exists) continue;
      if((directory.Attributes&FileAttributes.ReparsePoint)!=0) throw new IOException("Ren'Py game input path cannot be verified: "+searchRoot);
      foreach(var entry in directory.EnumerateFileSystemInfos()) {
        string l=Lower(entry.Name);
        if(Extension(entry.Name)) result.Add("refuse-extension\t"+searchRoot+"/"+entry.Name);
        else if(Ends(l,".rpi") || (entry.Name.StartsWith(".",StringComparison.Ordinal) && Ends(l,".rpa"))) result.Add("refuse-archive\t"+searchRoot+"/"+entry.Name);
      }
      string prefix=Lower(searchRoot)+"/tl/"+folded;
      var pending=new Stack<Tuple<DirectoryInfo,string,int>>();
      pending.Push(Tuple.Create(directory,searchRoot,0));
      while(pending.Count>0) {
        var item=pending.Pop();
        var entries=new List<FileSystemInfo>(item.Item1.EnumerateFileSystemInfos());
        var names=new HashSet<string>(StringComparer.Ordinal);
        foreach(var entry in entries) names.Add(Lower(entry.Name));
        foreach(var entry in entries) {
          if(++count>limit) throw new IOException("Ren'Py game input entry limit exceeded");
          // renpy.loader.walkdir skips dot names without descending.
          if(entry.Name.StartsWith(".",StringComparison.Ordinal)) continue;
          string relative=item.Item2+"/"+entry.Name;
          if(Ambiguous(entry.Name) || entry.Name.IndexOf(':')>=0 || (entry.Attributes&FileAttributes.ReparsePoint)!=0)
            throw new IOException("Ren'Py game input path cannot be verified: "+relative);
          string lowered=Lower(relative);
          bool inNamespace=lowered==prefix || lowered.StartsWith(prefix+"/",StringComparison.Ordinal);
          if((entry.Attributes&FileAttributes.Directory)!=0) {
            if(inNamespace) result.Add("namespace\t"+relative);
            if(item.Item3>=maxDepth) throw new IOException("Ren'Py game input depth limit exceeded");
            pending.Push(Tuple.Create((DirectoryInfo)entry,relative,item.Item3+1));
            continue;
          }
          if(inNamespace) { result.Add("namespace\t"+relative); continue; }
          string role=Classify(entry.Name,names,item.Item2==searchRoot);
          if(role==null) continue;
          if(role=="string_table" && Lower(entry.Name).Substring(0,entry.Name.Length-4)==folded) result.Add("namespace\t"+relative);
          else if(role=="refused_archive") result.Add("refuse-archive\t"+relative);
          else result.Add(role+"\t"+relative);
        }
      }
    }
    return result;
  }
  // Same rule as renpy_script_inputs.launch_root_refusals: bootstrap runs environment.txt
  // (also beside a .app bundle in the path), base/update/version.json switches the base
  // directory and path_to_gamedir prefers a folder named after the executable to game.
  static bool Present(string path) { return File.Exists(path) || Directory.Exists(path); }
  public static List<string> RootRefusals(string root,string executable) {
    var result=new List<string>();
    if(Present(Path.Combine(root,"environment.txt"))) result.Add("environment.txt");
    string alternate=Path.GetFullPath(Path.Combine(root,"renpy_base"));
    int app=alternate.IndexOf(".app",StringComparison.Ordinal);
    if(app>=0 && Present(Path.Combine(alternate.Substring(0,app+4),"environment.txt"))) result.Add(Path.Combine(alternate.Substring(0,app+4),"environment.txt"));
    if(Present(Path.Combine(root,"base\\update\\version.json"))) result.Add("base/update/version.json");
    int dot=executable.IndexOf('.');
    string name=dot<0 ? executable : executable.Substring(0,dot);
    var candidates=new List<string>(); candidates.Add(name);
    for(int i=0;i<name.Length;i++) if(name[i]==' ' || name[i]=='_') candidates.Add(name.Substring(i+1));
    foreach(string candidate in candidates) {
      if(Lower(candidate)=="game") break;
      if(candidate=="renpy") continue;
      if(candidate.Length==0 || Ambiguous(candidate) || candidate.IndexOf(':')>=0) { result.Add(candidate.Length==0 ? executable : candidate); continue; }
      if(Directory.Exists(Path.Combine(root,candidate))) result.Add(candidate);
    }
    return result;
  }
  // Same rule as renpy_runtime_family.runtime_line: a Python 3 Windows runtime and no
  // Python 2 or unprefixed (pre-7.5) runtime folder. Returns null or the refused name.
  public static string RuntimeLine(string root) {
    var lib=new DirectoryInfo(Path.Combine(root,"lib")); bool py3=false;
    if(lib.Exists) foreach(var entry in lib.EnumerateFileSystemInfos()) {
      string l=Lower(entry.Name);
      foreach(string prefix in new string[]{"py2-","python2","windows-","linux-","mac-","darwin-"})
        if(l.StartsWith(prefix,StringComparison.Ordinal)) return "lib/"+l;
      if(l.StartsWith("py3-windows-",StringComparison.Ordinal)) py3=true;
    }
    return py3 ? null : "lib/py3-windows-*";
  }
  // renpy_archive.ArchiveIndex.index_sha256: the RPA-3.0 header line and the index region.
  // Raw bytes only; the index is never decompressed or interpreted.
  // The caller opens the stream and checks its identity and link count first.
  public static string IndexDigest(FileStream stream) {
    {
      var header=new List<byte>(); int value;
      while(header.Count<128 && (value=stream.ReadByte())>=0) { header.Add((byte)value); if(value=='\n') break; }
      string text=System.Text.Encoding.ASCII.GetString(header.ToArray());
      var match=Regex.Match(text,"\\ARPA-3\\.0 ([0-9a-fA-F]{16}) ([0-9a-fA-F]{8})\n\\z",RegexOptions.CultureInvariant);
      if(!match.Success) throw new IOException("Unsupported Ren'Py archive header");
      long offset=Convert.ToInt64(match.Groups[1].Value,16); long size=stream.Length;
      if(offset<header.Count || offset>=size || size-offset>4194304) throw new IOException("Invalid Ren'Py archive index bounds");
      stream.Seek(offset,SeekOrigin.Begin);
      var tail=new byte[size-offset]; int read=0;
      while(read<tail.Length) { int n=stream.Read(tail,read,tail.Length-read); if(n<=0) throw new IOException("Truncated Ren'Py archive index"); read+=n; }
      using(var sha=System.Security.Cryptography.SHA256.Create()) {
        sha.TransformBlock(header.ToArray(),0,header.Count,null,0);
        sha.TransformFinalBlock(tail,0,tail.Length);
        return BitConverter.ToString(sha.Hash).Replace("-","").ToLowerInvariant();
      }
    }
  }
}
'@

function V4Invalid { throw 'Invalid format-4 manifest.' }
function V4Text($Value,[int]$Limit) { return $Value -is [string] -and $Value.Length -gt 0 -and $Value.Length -le $Limit }
function V4Count($Value) { return $Value -is [int] -or $Value -is [long] }
# PowerShell -ceq, -cin, @{} keys and String.StartsWith(string) compare with the current
# culture, which ignores code points such as U+00AD and U+200D and folds Turkish dotted
# I. Paths, roles and typed words are compared ordinally, like the exporter's exact keys.
function V4Eq($Left,$Right) { return $Left -is [string] -and $Right -is [string] -and [string]::Equals($Left,$Right,[StringComparison]::Ordinal) }
function V4In($Value,[string[]]$Allowed) {
    foreach ($item in $Allowed) { if (V4Eq $Value $item) { return $true } }
    return $false
}
function V4Starts([string]$Value,[string]$Prefix) { return $Value.StartsWith($Prefix,[StringComparison]::Ordinal) }
function V4Ends([string]$Value,[string]$Suffix) { return $Value.EndsWith($Suffix,[StringComparison]::Ordinal) }
# Syntax only: a game-relative path without drive, root, '.', '..', dot names or Windows
# device and ambiguous names. Files are opened later under a verified root.
function V4Relative($Relative) {
    if (-not (V4Text $Relative 2048) -or $Relative.Contains(':') -or $Relative.Contains('\') -or (V4Starts $Relative '/')) { V4Invalid }
    foreach ($part in $Relative.Split('/')) {
        if (-not $part -or (V4Starts $part '.') -or [RecipientPath]::Ambiguous($part)) { V4Invalid }
    }
}
function V4Digest($Value) { return $Value -is [string] -and $Value -cmatch '^[a-f0-9]{64}$' }

# Manifest values are data: validated here before any folder prompt, game read or write.
if ($package.package_id -isnot [string] -or $package.package_id -cnotmatch '^[a-f0-9]{32}$' -or -not (V4Eq $package.metadata_folder ('.unitytranslator/renpy-additive/'+$package.package_id)) -or -not (V4Eq $package.launcher 'Play-Translated.cmd')) { V4Invalid }
if ($package.language -isnot [string] -or $package.language -cnotmatch '\A[A-Za-z_][A-Za-z_0-9]{0,127}\z' -or (V4In $package.language @('None','python','style','default','strings')) -or $package.native_format_version -notin @(1,2)) { V4Invalid }
if (-not (V4Eq $package.input_policy 'renpy-script-inputs-v1') -or -not (V4Digest $package.launcher_sha256)) { V4Invalid }
if ($package.game_executable -isnot [string] -or $package.game_executable -match '[\\/]' -or -not [string]::Equals([IO.Path]::GetExtension($package.game_executable),'.exe',[StringComparison]::OrdinalIgnoreCase) -or $null -eq $package.executable -or -not (V4Eq $package.executable.path $package.game_executable) -or -not (V4Digest $package.executable.sha256) -or -not (V4Count $package.executable.bytes)) { V4Invalid }
V4Relative $package.game_executable
$family = $package.runtime_family
if ($null -eq $family -or $family.id -isnot [string] -or $family.id -cnotmatch '^renpy-[0-9]+\.[0-9]+-tl-v[0-9]+$' -or -not (V4In $family.evidence_status @('static','runtime')) -or -not (V4Count $family.table_version) -or -not (V4Digest $family.contracts_sha256) -or -not (V4Eq $family.runtime_line 'python3')) { V4Invalid }
$gaps = $package.static_evidence_gaps
if ($null -eq $gaps -or -not (V4Count $gaps.unscanned_compiled_scripts) -or $gaps.unscanned_compiled_scripts -lt 0 -or $gaps.unscanned_compiled_scripts -gt 1000000) { V4Invalid }
if ((V4Eq $family.evidence_status 'runtime') -and -not (V4In $family.id $script:RuntimeVerifiedFamilies)) { throw 'Runtime family evidence is not recorded in this installer; nothing was written.' }
$script:staticFamily = V4Eq $family.evidence_status 'static'
if ($Pilot -and -not $script:staticFamily) { throw 'The -Pilot switch applies only to a static Ren''Py runtime family; use Install.cmd. Nothing was written.' }
# Fixed language selector (template renpy-language-selector-v1, the same lines as
# renpy_language_selector.py). The recipient renders it from this copy; only the validated
# language identifier varies. Packages whose selector contracts or game scripts did not
# allow it carry no language_selector object and no selector file.
$script:SelectorStem = 'unitytranslator_language_selector'
$script:SelectorSuffixes = @('.rpy','.rpyc','.rpym','.rpymc','_ren.py')
$script:SelectorLines = @(
    '# UnityTranslator language selector (renpy-language-selector-v1).',
    '# Added by a UnityTranslator language patch and removed with it. Fixed text:',
    '# it defines no store variables, labels or screens and switches the language',
    '# with renpy.change_language, as the Language action does.',
    '# Alt+L switches between the original language and {language}.',
    '',
    'init 999 python hide:',
    '',
    '    def unitytranslator_toggle_language():',
    '        if _preferences.language == "{language}":',
    '            renpy.change_language(None)',
    '        elif "{language}" in renpy.known_languages():',
    '            renpy.change_language("{language}")',
    '',
    '    config.underlay.append(renpy.Keymap(alt_K_l=unitytranslator_toggle_language))'
)
$script:selector = $null; $script:selectorBytes = $null; $script:selectorKey = $null
# Property names are matched ordinally; PowerShell member access ignores case.
$selectorProperty = @($package.PSObject.Properties | Where-Object { [string]::Equals($_.Name,'language_selector',[StringComparison]::OrdinalIgnoreCase) })
if ($selectorProperty.Count) {
    $script:selector = $selectorProperty[0].Value
    $selectorNames = @('template','path','file','key','contracts_sha256','sha256','bytes')
    $valid = $selectorProperty.Count -eq 1 -and (V4Eq $selectorProperty[0].Name 'language_selector') -and $script:selector -is [Management.Automation.PSCustomObject]
    if ($valid) {
        $names = @($script:selector.PSObject.Properties | ForEach-Object { $_.Name })
        $valid = $names.Count -eq $selectorNames.Count
        foreach ($name in $names) { if (-not (V4In $name $selectorNames)) { $valid = $false } }
    }
    if ($valid) { $valid = (V4Eq $script:selector.template 'renpy-language-selector-v1') -and (V4Eq $script:selector.path ('game/'+$script:SelectorStem+'.rpy')) -and (V4Eq $script:selector.file ('selector/'+$script:SelectorStem+'.rpy')) -and (V4Eq $script:selector.key 'alt_K_l') -and (V4Digest $script:selector.contracts_sha256) -and (V4Digest $script:selector.sha256) -and (V4Count $script:selector.bytes) }
    if ($valid) {
        # LF line ends and plain ordinal replacement, never a here-string or a format string.
        $script:selectorBytes = [Text.Encoding]::ASCII.GetBytes((($script:SelectorLines -join "`n")+"`n").Replace('{language}',$package.language))
        $valid = $script:selectorBytes.Length -eq $script:selector.bytes -and (BytesDigest $script:selectorBytes) -ceq $script:selector.sha256
    }
    if (-not $valid) { throw 'Invalid language selector; nothing was written.' }
    $script:selectorKey = [RenpyInputsV4]::Lower($script:selector.path)
}
$approvals = $package.approvals
if ($null -eq $approvals -or -not (V4Eq $approvals.file 'evidence/approvals.json') -or $approvals.format_version -ne 1 -or -not (V4Count $approvals.records) -or $approvals.records -ne $package.records -or $approvals.records -lt 1 -or $approvals.records -gt 10000000 -or -not (V4Count $approvals.bytes) -or $approvals.bytes -lt 1 -or $approvals.bytes -gt 268435456 -or -not (V4Digest $approvals.sha256)) { V4Invalid }
$inputs = @($package.script_inputs); $archives = @($package.archives); $engine = @($family.engine_files); $payloads = @($package.payloads)
if ($inputs.Count -lt 1 -or $inputs.Count -gt 100000 -or $archives.Count -gt 4096 -or $engine.Count -lt 1 -or $engine.Count -gt 64 -or $payloads.Count -lt 1 -or $payloads.Count -gt 512) { V4Invalid }
# Path-keyed tables use ordinal keys; keys are ASCII-lowered like the exporter's walk.
$script:v4Bound = [Collections.Generic.Dictionary[string,object]]::new([StringComparer]::Ordinal)
$script:v4Keys = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
$script:payloadPaths = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
$languagePrefix = 'game/tl/'+[RenpyInputsV4]::Lower($package.language)+'/'
function V4Searched([string]$Key) { return (V4Starts $Key 'game/') -or (V4Starts $Key 'renpy/common/') }
foreach ($entry in $inputs+$archives+$engine+$payloads) {
    V4Relative $entry.path
    $key = [RenpyInputsV4]::Lower($entry.path)
    if (-not (V4Count $entry.bytes) -or $entry.bytes -lt 0 -or -not $script:v4Keys.Add($key)) { V4Invalid }
}
foreach ($entry in $inputs) {
    $key = [RenpyInputsV4]::Lower($entry.path)
    if (-not (V4Digest $entry.sha256) -or -not (V4In $entry.role @('source','script','python_module','string_table','compiled_only','script_version')) -or -not (V4Searched $key) -or (V4Starts $key $languagePrefix)) { V4Invalid }
    $script:v4Bound[$key] = $entry
}
foreach ($entry in $archives) {
    $key = [RenpyInputsV4]::Lower($entry.path)
    if (-not (V4Digest $entry.index_sha256) -or -not (V4In $entry.role @('script_archive','asset_archive')) -or (V4Eq $entry.role 'script_archive') -ne ($null -ne $entry.PSObject.Properties['sha256']) -or -not (V4Ends $key '.rpa') -or -not (V4Searched $key) -or (V4Starts $key $languagePrefix)) { V4Invalid }
    if ((V4Eq $entry.role 'script_archive') -and -not (V4Digest $entry.sha256)) { V4Invalid }
    $script:v4Bound[$key] = $entry
}
foreach ($entry in $engine) {
    $key = [RenpyInputsV4]::Lower($entry.path)
    if (-not (V4Digest $entry.sha256) -or -not (V4In $entry.role @('runtime-family','source-dialect','version','root-launcher','language-selector'))) { V4Invalid }
    if ((V4Eq $entry.role 'language-selector') -and $null -eq $script:selector) { V4Invalid }
    if (V4Eq $entry.role 'root-launcher') { if ($key.Contains('/') -or -not (V4Ends $key '.py')) { V4Invalid } }
    elseif (-not (V4Starts $key 'renpy/')) { V4Invalid }
    foreach ($name in @($entry.contracts)) { if ($null -ne $name -and -not (V4Text $name 256)) { V4Invalid } }
    if (V4Starts $key 'renpy/common/') { $script:v4Bound[$key] = $entry }
}
$payloadTotal = [long]0
foreach ($entry in $payloads) {
    if (-not (V4Digest $entry.sha256) -or $entry.path -cnotmatch ('^game/tl/'+[regex]::Escape($package.language)+'/ut_[a-f0-9]{64}(?:_[0-9]{4})?\.rpy$') -or $entry.bytes -gt 2097152) { throw 'Invalid native payload path or size.' }
    [void]$script:payloadPaths.Add([RenpyInputsV4]::Lower($entry.path))
    $payloadTotal += $entry.bytes
}
if ($payloadTotal -gt 67108864) { throw 'Invalid payload budget or launcher evidence.' }
if ($gaps.unscanned_compiled_scripts -lt @($inputs | Where-Object { V4Eq $_.role 'compiled_only' }).Count) { V4Invalid }
if ($null -ne $script:selector) {
    # The exporter refuses games that already use the selector's script name, so no bound
    # input, archive, engine file or payload may have it.
    foreach ($base in @('game','renpy/common')) {
        foreach ($suffix in $script:SelectorSuffixes) { if ($script:v4Keys.Contains($base+'/'+$script:SelectorStem+$suffix)) { V4Invalid } }
    }
    [void]$script:v4Keys.Add($script:selectorKey)
}
if ($OutputParent) { throw 'This patch installs additions into the game folder; no output parent is used.' }
$languageRelative = 'game/tl/'+$package.language
# Entries a launch may find in the owned language namespace: the payloads and the
# compiled sidecars Ren'Py writes beside them.
$script:v4Namespace = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
[void]$script:v4Namespace.Add([RenpyInputsV4]::Lower($languageRelative))
foreach ($entry in $payloads) {
    [void]$script:v4Namespace.Add([RenpyInputsV4]::Lower($entry.path))
    [void]$script:v4Namespace.Add([RenpyInputsV4]::Lower($entry.path+'c'))
}
$script:notice = if ($script:staticFamily) { [string]$package.installation_notice } else { '' }
if ($script:staticFamily -and -not (V4Text $script:notice 2000)) { V4Invalid }
# Remove.cmd keeps this package's metadata folder as the audit record, so the same ZIP
# cannot be installed into that game folder again.
$script:reinstallNote = 'Installing again into this game folder needs a newly exported ZIP: Remove.cmd keeps this package''s metadata folder ('+$package.metadata_folder+') as an audit record.'

function V4File([string]$Root,[string]$Relative) { return [IO.Path]::Combine($Root,$Relative.Replace('/','\')) }
function V4Same([string]$Path,$Entry) {
    $info = [IO.FileInfo]::new($Path)
    return $info.Exists -and $info.Length -eq $Entry.bytes -and (Digest $Path) -ceq $Entry.sha256
}
function V4Engine([string]$Root) {
    $line = [RenpyInputsV4]::RuntimeLine($Root)
    if ($null -ne $line) { throw ('Unverified Ren''Py runtime line: '+$line+'. This package matches only the Python 3 runtime of family '+$family.id+'. Nothing was written.') }
    $redirect = @([RenpyInputsV4]::RootRefusals($Root,$package.game_executable))
    if ($redirect.Count) { throw ('The game folder can redirect the Ren''Py launch away from the verified game files: '+$redirect[0]+'. Nothing was written.') }
    foreach ($entry in $engine) {
        $path = Confined $Root $entry.path
        if (-not (V4Same $path $entry)) { throw ('Ren''Py runtime family evidence changed: '+$entry.path+' ('+(@($entry.contracts) -join ', ')+'). This package matches only the engine files verified for family '+$family.id+'. Nothing was written.') }
    }
    if (-not (V4Same (Confined $Root $package.executable.path) $package.executable)) { throw 'The game executable differs from the reviewed build.' }
}
function V4Inputs([string]$Root,[string]$Phase) {
    try { $lines = [RenpyInputsV4]::Walk($Root,$package.language,200000,32) }
    catch { throw ('Game input inspection failed: '+$_.Exception.GetBaseException().Message) }
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($line in $lines) {
        $parts = $line.Split([char]9,2); $kind = $parts[0]; $relative = $parts[1]
        if (V4Eq $kind 'refuse-extension') { throw ('A Ren''Py extension cannot be verified: '+$relative+'. Nothing was written.') }
        if (V4Eq $kind 'refuse-archive') { throw ('A Ren''Py archive cannot be verified for the target language namespace: '+$relative+'. Nothing was written.') }
        $key = [RenpyInputsV4]::Lower($relative)
        if (V4Eq $kind 'namespace') {
            if ((V4Eq $Phase 'Install') -or -not $script:v4Namespace.Contains($key)) { throw ('The target language namespace already contains '+$relative+'; nothing was written.') }
            continue
        }
        # The owned selector is checked by its exact bytes (V4SelectorInstalled).
        if ($null -ne $script:selector -and -not (V4Eq $Phase 'Install') -and (V4Eq $kind 'script') -and (V4Eq $key $script:selectorKey)) { continue }
        $entry = $null
        if (-not $script:v4Bound.TryGetValue($key,[ref]$entry) -or ((V4Eq $kind 'archive') -ne ($null -ne $entry.PSObject.Properties['index_sha256']))) { throw ('Unreviewed game script, archive or compiled script: '+$relative) }
        [void]$seen.Add($key)
    }
    foreach ($key in $script:v4Bound.Keys) {
        if (-not $seen.Contains($key)) { throw ('Reviewed game input missing: '+$script:v4Bound[$key].path) }
    }
    foreach ($entry in $inputs) {
        if (-not (V4Same (V4File $Root $entry.path) $entry)) { throw ('Reviewed game input changed: '+$entry.path) }
    }
    foreach ($entry in $archives) {
        $path = V4File $Root $entry.path
        if ([IO.FileInfo]::new($path).Length -ne $entry.bytes -or ((V4Eq $entry.role 'script_archive') -and (Digest $path) -cne $entry.sha256)) { throw ('Reviewed game archive changed: '+$entry.path) }
        $index = $null
        try {
            $stream = [IO.FileStream]::new($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
            try { [void][RecipientIdentity]::ReadHandle($stream.SafeFileHandle); $index = [RenpyInputsV4]::IndexDigest($stream) } finally { $stream.Dispose() }
        } catch { throw ('Reviewed game archive changed: '+$entry.path) }
        if ($index -cne $entry.index_sha256) { throw ('Reviewed game archive changed: '+$entry.path) }
    }
}
function V4Payloads([string]$Root,[bool]$Staged) {
    # Staged payloads pass the full native grammar once; installed files are bound by hash.
    if ($Staged) { $script:nativeBlocks.Clear(); $script:nativeKeys.Clear() }
    foreach ($entry in $payloads) {
        $path = if ($Staged) { Confined $Root ('payload/'+$entry.path) } else { Confined $Root $entry.path }
        if (-not (V4Same $path $entry)) { throw 'Translation payload integrity mismatch.' }
        if ($Staged) { CheckNative $path }
    }
}
# Refuses before any write: Ren'Py merges script names by stem at the top of either script
# root, so any existing entry with the selector's name would replace or shadow it.
function V4SelectorClear([string]$Root) {
    if ($null -eq $script:selector) { return }
    foreach ($base in @('game','renpy/common')) {
        foreach ($suffix in $script:SelectorSuffixes) {
            $relative = $base+'/'+$script:SelectorStem+$suffix
            if (Test-Path -LiteralPath (Confined $Root $relative)) { throw ('The language selector path is already used by the game: '+$relative+'. Nothing was written.') }
        }
    }
}
# The installed selector must keep the exact pinned bytes; its paired .rpyc is ignored
# like the other paired sidecars, any other entry with its name stays unreviewed.
function V4SelectorInstalled([string]$Root) {
    if ($null -eq $script:selector) { return }
    if (-not (V4Same (Confined $Root $script:selector.path) $script:selector)) { throw 'Installed language selector changed or missing.' }
}
function V4Approvals {
    $path = Confined $packageRoot $approvals.file
    if (-not (V4Same $path $approvals)) { throw 'Approval evidence changed.' }
}
# Parents the installation creates, listed in the reviewed plan; removal deletes each one
# only when it is empty and keeps the identity recorded at creation.
function V4CreatedDirectories([string]$Root) {
    $created = @()
    foreach ($relative in @('game/tl','.unitytranslator','.unitytranslator/renpy-additive')) {
        $path = Confined $Root $relative
        if (Test-Path -LiteralPath $path -PathType Container) { continue }
        # A file in place of a parent folder would fail half-way through installation.
        if (Test-Path -LiteralPath $path) { throw ('A patch folder exists as a file: '+$relative+'. Nothing was written.') }
        $created += $relative
    }
    return $created
}
# Create-new write for installation files. The created file is remembered before its
# journal record or any byte is written, so a failed write (I/O error, full disk, failed
# journal record or integrity check) can remove exactly the file this run created.
$script:v4Pending = $null
function V4WriteNew([string]$Relative,[byte[]]$Bytes) {
    $digest = BytesDigest $Bytes
    $path = Confined $target $Relative
    NeedDirectory ([IO.Path]::GetDirectoryName($path))
    $path = Confined $target $Relative
    $output = [IO.File]::Open($path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    $script:v4Pending = @{path=$Relative;identity=$null}
    try {
        $identity = [RecipientIdentity]::ReadHandle($output.SafeFileHandle)
        $script:v4Pending.identity = $identity
        Journal @{path=$Relative;sha256=$digest;identity=$identity}
        $output.Write($Bytes,0,$Bytes.Length); $output.Flush($true)
    } finally { $output.Dispose() }
    if ((Digest $path) -cne $digest) { throw 'Written file integrity check failed.' }
    $script:v4Pending = $null
    return @{path=$Relative;sha256=$digest;identity=$identity}
}
# After a failed V4WriteNew: delete the file it created. This run created it, so its
# identity binds it and its partly written content is expected to differ from the plan.
# Returns $null when nothing is left, otherwise the kept entry (path and identity).
function V4DropPending {
    $entry = $script:v4Pending; $script:v4Pending = $null
    if ($null -eq $entry) { return $null }
    try {
        $path = Confined $target $entry.path
        if (-not (Test-Path -LiteralPath $path)) { return $null }
        if ($entry.identity -and [RecipientIdentity]::DeleteUnchanged($path,$entry.identity,(Digest $path))) { return $null }
    } catch { }
    return $entry
}
# Undo a failed installation start: delete the file a failed write created, this run's
# unchanged proof files and journal, then the folders it created (newest first) when they
# are empty and keep the identity read at creation. The journal stays whenever a file
# stays, because it is then the only record of that file. Returns what had to stay.
function V4Rollback($Made,$Files,[string]$JournalPath,$JournalIdentity) {
    $retained = @()
    if ($null -ne $script:journalStream) { $script:journalStream.Dispose(); $script:journalStream = $null }
    $kept = V4DropPending
    if ($null -ne $kept) { $retained += $kept.path }
    foreach ($entry in @($Files)) {
        $deleted = $false
        try { $deleted = [RecipientIdentity]::DeleteUnchanged((Confined $target $entry.path),$entry.identity,$entry.sha256) } catch { }
        if (-not $deleted) { $retained += $entry.path }
    }
    if ($retained.Count) { $retained += ($package.metadata_folder+'/install-journal.jsonl') }
    elseif ($JournalIdentity) {
        $deleted = $false
        try { $deleted = [RecipientIdentity]::DeleteUnchanged($JournalPath,$JournalIdentity,(Digest $JournalPath)) } catch { }
        if (-not $deleted) { $retained += ($package.metadata_folder+'/install-journal.jsonl') }
    }
    for ($index = $Made.Count-1; $index -ge 0; $index--) {
        $path = $Made[$index][0]
        if ($script:directoryGuards.ContainsKey($path)) { $script:directoryGuards[$path].Dispose(); $script:directoryGuards.Remove($path) }
        $deleted = $false
        try { $deleted = [RecipientIdentity]::DeleteEmptyDirectory($path,$Made[$index][1]) } catch { }
        if (-not $deleted) { $retained += $Made[$index][2] }
    }
    return $retained
}
# A failed payload or receipt write: drop the file the failed write created, record a
# file that could not be dropped as partial (Remove.cmd deletes it by identity) and write
# an 'incomplete' receipt so Remove.cmd can remove this run's additions.
function V4Incomplete($Receipt,[string]$ReceiptPath) {
    $kept = V4DropPending
    $Receipt.status = 'incomplete'
    $Receipt.partial_files = @(if ($null -ne $kept -and $kept.identity) { [ordered]@{path=$kept.path;identity=$kept.identity} })
    $recorded = $false
    try { $null = V4WriteNew $ReceiptPath ([Text.UTF8Encoding]::new($false).GetBytes(($Receipt | ConvertTo-Json -Depth 12))); $recorded = $true } catch { $null = V4DropPending }
    $partly = if ($null -ne $kept) { ' A partly written file stays: '+$kept.path+'.' } else { '' }
    if ($recorded) { Write-Warning ('Incomplete additions retained with an incomplete receipt; run Remove.cmd to remove unchanged owned files.'+$partly) }
    else { Write-Warning ('Incomplete additions retained without a receipt; '+$package.metadata_folder+'/install-journal.jsonl lists them. Remove.cmd cannot remove them.'+$partly) }
    return $recorded
}
function V4Receipt([string]$Root,[bool]$Launching) {
    $path = Confined $Root ($package.metadata_folder+'/receipt.json')
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw ('No installation receipt: '+$package.metadata_folder+'/receipt.json. An interrupted installation is listed in install-journal.jsonl there; Remove.cmd removes only receipt-owned files. Nothing was changed.') }
    if ((Get-Item -LiteralPath $path).Length -gt 16777216) { throw 'Oversized installation receipt.' }
    $result = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    $statuses = if ($Launching) { @('installed') } else { @('installed','installed_unverified','incomplete') }
    # Windows paths ignore case, and the folder may be typed, picked in a dialog or taken
    # from the launcher's own location; game_identity (volume and file ID) binds the folder.
    if ($result.format_version -ne 4 -or -not (V4In $result.status $statuses) -or $result.target -isnot [string] -or -not [string]::Equals($result.target,$Root,[StringComparison]::OrdinalIgnoreCase) -or -not (V4Eq $result.package_id $package.package_id) -or -not (V4Eq $result.manifest_sha256 $manifestHash) -or $null -eq $result.runtime_family -or -not (V4Eq $result.runtime_family.id $family.id) -or -not (V4Eq $result.game_identity ([RecipientIdentity]::ReadHandle($script:directoryGuards[$Root])))) { throw 'Installation game identity mismatch.' }
    if ($Launching) {
        # The receipt is written before the post-installation check; only a passing check
        # recorded for this receipt makes the patch launchable.
        $checkPath = Confined $Root ($package.metadata_folder+'/post-check.json')
        if (-not (Test-Path -LiteralPath $checkPath -PathType Leaf)) { throw ('The post-installation check did not complete; run Remove.cmd. '+$script:reinstallNote) }
        if ((Get-Item -LiteralPath $checkPath).Length -gt 1048576) { throw ('The post-installation check did not pass; run Remove.cmd. '+$script:reinstallNote) }
        $check = $null
        try { $check = Get-Content -LiteralPath $checkPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { }
        if ($null -eq $check -or $check.format_version -ne 4 -or -not (V4Eq $check.status 'verified') -or -not (V4Eq $check.receipt_sha256 (Digest $path))) { throw ('The post-installation check did not pass; run Remove.cmd. '+$script:reinstallNote) }
    }
    $metadataPath = Confined $Root $package.metadata_folder
    NeedDirectory $metadataPath
    if ([RecipientIdentity]::ReadHandle($script:directoryGuards[$metadataPath]) -cne $result.metadata_identity) { throw 'Installation metadata directory changed.' }
    $languagePath = Confined $Root $languageRelative
    if (Test-Path -LiteralPath $languagePath) {
        NeedDirectory $languagePath
        if ([RecipientIdentity]::ReadHandle($script:directoryGuards[$languagePath]) -cne $result.language_identity) { throw 'Translation directory changed.' }
    } elseif ($Launching) { throw 'Installed translation directory is missing.' }
    $allowed = [Collections.Generic.Dictionary[string,object]]::new([StringComparer]::Ordinal)
    foreach ($entry in $payloads) { $allowed[[RenpyInputsV4]::Lower($entry.path)] = $entry.sha256 }
    $allowed[[RenpyInputsV4]::Lower($package.launcher)] = $package.launcher_sha256
    if ($null -ne $script:selector) { $allowed[$script:selectorKey] = $script:selector.sha256 }
    $allowed[[RenpyInputsV4]::Lower($package.metadata_folder+'/package.json')] = $manifestHash
    $allowed[[RenpyInputsV4]::Lower($package.metadata_folder+'/renpy-copy.ps1')] = $package.installer_sha256
    $allowed[[RenpyInputsV4]::Lower($package.metadata_folder+'/renpy-additive-v4.ps1')] = $package.addon_sha256
    $allowed[[RenpyInputsV4]::Lower($package.metadata_folder+'/reviewed-plan.json')] = $result.reviewed_plan_file_sha256
    $allowed[[RenpyInputsV4]::Lower($package.metadata_folder+'/install-start.json')] = $result.installation_start_sha256
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($entry in @($result.files)) {
        if ($entry.path -isnot [string]) { throw 'Receipt claims an unowned file.' }
        $key = [RenpyInputsV4]::Lower($entry.path)
        if (-not $allowed.ContainsKey($key) -or -not (V4Eq $allowed[$key] $entry.sha256) -or $entry.identity -cnotmatch '^[A-F0-9]{8}:[A-F0-9]{16}$' -or -not $seen.Add($key)) { throw 'Receipt claims an unowned file.' }
        $null = Confined $Root $entry.path
    }
    if (-not (V4Eq $result.status 'incomplete') -and $seen.Count -ne $allowed.Count) { throw 'Incomplete ownership receipt.' }
    # An incomplete receipt may name one partly written file of this run by identity.
    $partial = @(V4Partial $result)
    if ($partial.Count -gt 1 -or ($partial.Count -and -not (V4Eq $result.status 'incomplete'))) { throw 'Receipt claims an unowned file.' }
    foreach ($entry in $partial) {
        if ($entry.path -isnot [string]) { throw 'Receipt claims an unowned file.' }
        $key = [RenpyInputsV4]::Lower($entry.path)
        if (-not $allowed.ContainsKey($key) -or $entry.identity -cnotmatch '^[A-F0-9]{8}:[A-F0-9]{16}$' -or -not $seen.Add($key)) { throw 'Receipt claims an unowned file.' }
        $null = Confined $Root $entry.path
    }
    foreach ($name in @('reviewed-plan.json','install-start.json')) {
        $entry = @($result.files | Where-Object { V4Eq $_.path ($package.metadata_folder+'/'+$name) })[0]
        if ($null -eq $entry) { throw 'Incomplete ownership receipt.' }
        $proof = Confined $Root $entry.path
        if ([RecipientIdentity]::Read($proof) -cne $entry.identity -or (Digest $proof) -cne $entry.sha256) { throw 'Immutable installation proof changed.' }
    }
    foreach ($entry in @($result.directories)) {
        if ($null -eq $entry) { continue }
        if (-not (V4In $entry.path @('game/tl','.unitytranslator','.unitytranslator/renpy-additive')) -or $entry.identity -cnotmatch '^[A-F0-9]{8}:[A-F0-9]{16}$') { throw 'Receipt claims an unowned file.' }
    }
    return $result
}
# Partly written files an incomplete receipt names (absent from other receipts).
function V4Partial($Receipt) {
    if ($null -eq $Receipt.PSObject.Properties['partial_files']) { return @() }
    return @(@($Receipt.partial_files) | Where-Object { $null -ne $_ })
}
function V4Blockers([string]$Root) {
    $result = @()
    foreach ($entry in $payloads) {
        if (Test-Path -LiteralPath (Confined $Root ($entry.path+'c'))) { $result += ($entry.path+'c') }
    }
    # An orphan selector .rpyc would keep the key active after removal.
    if ($null -ne $script:selector -and (Test-Path -LiteralPath (Confined $Root ($script:selector.path+'c')))) { $result += ($script:selector.path+'c') }
    return $result
}
# Names the blocking sidecars, so a stopped Remove.cmd says which files to delete.
function V4BlockerText([string[]]$Blockers) {
    $shown = @($Blockers | Select-Object -First 20)
    $text = ($shown -join ', ')
    if ($Blockers.Count -gt $shown.Count) { $text += (' and {0} more (Remove.cmd -GameFolder "<folder>" -ReviewOnly lists all)' -f ($Blockers.Count-$shown.Count)) }
    return $text
}
function V4Json($Value) { return ($Value | ConvertTo-Json -Depth 15) }

try {
    if ($Action -eq 'Launch') {
        $target = Checked ([IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName($packageRoot))))
        if (-not (V4Eq (Confined $target $package.metadata_folder) $packageRoot)) { throw 'Launch from the installed patch only.' }
        NeedDirectory $target
        $receipt = V4Receipt $target $true
        V4Engine $target; V4Inputs $target 'Launch'; V4Payloads $target $false; V4SelectorInstalled $target
        # The child process must not widen the search path or write strings into the owned
        # language folder; only RENPY_LANGUAGE is set for it.
        $cleared = @('RENPY_SEARCHPATH','RENPY_UPDATE_STRINGS','RENPY_UPDATE_TRANSLATIONS')
        $present = @($cleared | Where-Object { $null -ne [Environment]::GetEnvironmentVariable($_,'Process') })
        if ($ReviewOnly) {
            $shown = [ordered]@{action='Launch';executable=(Confined $target $package.game_executable);language=$package.language;runtime_family=$family.id;runtime_family_status=$family.evidence_status;cleared_environment=$present;language_preference_persists=$true;save_policy='game-default';game_started=$false}
            if ($null -ne $script:selector) { $shown['language_selector'] = 'Alt+L' }
            Write-Output (V4Json $shown)
            exit 0
        }
        $keys = @('RENPY_LANGUAGE')+$cleared
        $previous = @{}
        foreach ($key in $keys) { $previous[$key] = [Environment]::GetEnvironmentVariable($key,'Process') }
        try {
            foreach ($key in $cleared) { [Environment]::SetEnvironmentVariable($key,$null,'Process') }
            [Environment]::SetEnvironmentVariable('RENPY_LANGUAGE',$package.language,'Process')
            Start-Process -FilePath (Confined $target $package.game_executable) -WorkingDirectory $target | Out-Null
        } finally { foreach ($key in $keys) { [Environment]::SetEnvironmentVariable($key,$previous[$key],'Process') } }
        exit 0
    }
    if ($Action -eq 'Remove') {
        if (-not $InstallFolder) { $InstallFolder = $GameFolder }
        if (-not $InstallFolder) { $InstallFolder = SelectFolder 'Select the game folder containing this language patch' }
        $target = Checked $InstallFolder
        if (-not (Test-Path -LiteralPath $target -PathType Container)) { throw 'Existing installed game folder required.' }
        GameClosed $target; NeedDirectory $target
        $receipt = V4Receipt $target $false
        $blockers = @(V4Blockers $target)
        $removable = @(@($receipt.files) | Where-Object { -not $_.path.StartsWith($package.metadata_folder+'/',[StringComparison]::OrdinalIgnoreCase) })
        $partial = @(V4Partial $receipt | Where-Object { -not $_.path.StartsWith($package.metadata_folder+'/',[StringComparison]::OrdinalIgnoreCase) })
        $directories = @(@($receipt.directories) | Where-Object { $null -ne $_ })
        $removalRelative = ''
        for ($index=1; $index -le 1000; $index++) {
            $candidate = $package.metadata_folder+('/removal-{0:d4}.json' -f $index)
            if (-not (Test-Path -LiteralPath (Confined $target $candidate))) { $removalRelative=$candidate; break }
        }
        if (-not $removalRelative) { throw 'Removal audit limit exceeded; preserve existing receipts.' }
        $plan = [ordered]@{format_version=4;action='Remove';target=$target;manifest_sha256=$manifestHash;game_identity=$receipt.game_identity;runtime_family=$family.id;runtime_family_status=$family.evidence_status;installation_status=$receipt.status;files=$removable;partial_files=$partial;created_directories=@($directories | ForEach-Object { $_.path });unowned_compiled_sidecars=$blockers;can_remove=($blockers.Count -eq 0);retained_metadata=$package.metadata_folder;removal_receipt=$removalRelative}
        if ($null -ne $script:selector) { $plan['language_preference'] = 'Ren''Py keeps the stored language preference. Switch to the untranslated script language with Alt+L and close the game before removal, then delete only the files listed in unowned_compiled_sidecars. The selector is deleted last and kept while entries remain in the language folder. Removal does not change saves or persistent data.' }
        $binding = ($plan | ConvertTo-Json -Depth 12 -Compress)+"`n"+(Digest (Confined $target ($package.metadata_folder+'/receipt.json')))
        $planHash = BytesDigest ([Text.Encoding]::UTF8.GetBytes($binding))
        if ($ReviewOnly) { Write-Output (V4Json @{plan=$plan;sha256=$planHash}); exit 0 }
        if ($blockers.Count) { throw ('Unowned compiled .rpyc sidecars of the patch files exist: '+(V4BlockerText $blockers)+'. Review/remove only those sidecars manually, then retry. No patch file was removed.') }
        if ($ReviewedPlanSha256) {
            if ($ReviewedPlanSha256 -cne $planHash) { throw 'Reviewed plan changed; review again.' }
        } else {
            Write-Output ($plan | ConvertTo-Json -Depth 12)
            if (-not (V4Eq (Read-Host 'Review the file plan above. Type REMOVE') 'REMOVE')) { throw 'Operation not approved; nothing written.' }
            ForgetGameCheck
        }
        GameClosed $target
        $late = @(V4Blockers $target)
        if ($late.Count) { throw ('Compiled sidecars appeared after review; nothing removed: '+(V4BlockerText $late)) }
        $preserved = @()
        $selectorEntry = $null
        foreach ($entry in $removable) {
            # The selector is the way back; it is handled after the language folder below.
            if ($null -ne $script:selector -and (V4Eq $entry.path $script:selector.path)) { $selectorEntry = $entry; continue }
            GameClosed $target
            $path = Confined $target $entry.path
            if (-not (Test-Path -LiteralPath $path)) { continue }
            try {
                NeedDirectory ([IO.Path]::GetDirectoryName($path))
                if (-not [RecipientIdentity]::DeleteUnchanged($path,$entry.identity,$entry.sha256)) { $preserved += $entry.path }
            } catch { $preserved += $entry.path }
        }
        foreach ($entry in $partial) {
            # A file a failed installation write created and could not delete: this run's
            # identity binds it; its partly written content is expected to differ.
            GameClosed $target
            $path = Confined $target $entry.path
            if (-not (Test-Path -LiteralPath $path)) { continue }
            try {
                NeedDirectory ([IO.Path]::GetDirectoryName($path))
                if (-not [RecipientIdentity]::DeleteUnchanged($path,$entry.identity,(Digest $path))) { $preserved += $entry.path }
            } catch { $preserved += $entry.path }
        }
        $languagePath = Confined $target $languageRelative
        if ((Test-Path -LiteralPath $languagePath) -and $preserved.Count -eq 0) {
            if ($script:directoryGuards.ContainsKey($languagePath)) { $script:directoryGuards[$languagePath].Dispose(); $script:directoryGuards.Remove($languagePath) }
            try { $null = [RecipientIdentity]::DeleteEmptyDirectory($languagePath,$receipt.language_identity) } catch { }
        }
        # Ren'Py loads every script left in the language folder; name what removal kept.
        $unknown = @()
        if (Test-Path -LiteralPath $languagePath -PathType Container) {
            foreach ($item in ([IO.DirectoryInfo]::new($languagePath).EnumerateFileSystemInfos())) {
                $relative = $languageRelative+'/'+$item.Name
                if (-not (V4In $relative @($preserved)) -and $unknown.Count -lt 100) { $unknown += $relative }
            }
        }
        # Delete the selector last and only when the language folder is gone or empty:
        # kept, partial or unknown entries there still deliver the stored patch language.
        $selectorRetained = $null
        if ($null -ne $selectorEntry) {
            $path = Confined $target $selectorEntry.path
            $languageKept = (Test-Path -LiteralPath $languagePath -PathType Container) -and $null -ne ([IO.DirectoryInfo]::new($languagePath).EnumerateFileSystemInfos() | Select-Object -First 1)
            if ($languageKept -and (Test-Path -LiteralPath $path)) { $selectorRetained = $selectorEntry.path }
            elseif (Test-Path -LiteralPath $path) {
                GameClosed $target
                try {
                    NeedDirectory ([IO.Path]::GetDirectoryName($path))
                    if (-not [RecipientIdentity]::DeleteUnchanged($path,$selectorEntry.identity,$selectorEntry.sha256)) { $preserved += $selectorEntry.path }
                } catch { $preserved += $selectorEntry.path }
            }
        }
        $retained = @()
        foreach ($entry in @($directories | Sort-Object { $_.path.Length } -Descending)) {
            $path = Confined $target $entry.path
            if (-not (Test-Path -LiteralPath $path)) { continue }
            if ($script:directoryGuards.ContainsKey($path)) { $script:directoryGuards[$path].Dispose(); $script:directoryGuards.Remove($path) }
            $deleted = $false
            try { $deleted = [RecipientIdentity]::DeleteEmptyDirectory($path,$entry.identity) } catch { }
            if (-not $deleted) { $retained += $entry.path }
        }
        $status = if ($preserved.Count) { 'partial_removal_modified_files_preserved' } elseif ($unknown.Count) { 'partial_removal_unknown_entries_retained' } else { 'owned_additions_removed_audit_metadata_retained' }
        $report = [ordered]@{status=$status;target=$target;runtime_family_status=$family.evidence_status;changed_files_preserved=$preserved;language_directory_retained=(Test-Path -LiteralPath $languagePath);unknown_entries_retained=$unknown;created_directories_retained=$retained;reinstall=$script:reinstallNote;original_files_overwritten=$false;runtime_data_restored=$false;reviewed_plan_sha256=$planHash;removal_receipt=$removalRelative}
        if ($null -ne $script:selector) {
            $report['language_selector_retained'] = $selectorRetained
            if ($null -ne $selectorRetained) { $report['language_selector_note'] = 'Entries remain in the language folder and Ren''Py still loads them, so the language selector stays as the way back (Alt+L). Run Remove.cmd again after those entries are gone to delete it.' }
        }
        $null = WriteNew $removalRelative ([Text.UTF8Encoding]::new($false).GetBytes(($report | ConvertTo-Json -Depth 6)))
        Write-Output ($report | ConvertTo-Json -Depth 6)
        if ($preserved.Count -or $unknown.Count) { exit 2 }
        exit 0
    }
    if (-not $GameFolder) { $GameFolder = SelectFolder $(if ($script:staticFamily) { 'Select a FULL COPY of the game folder for this pilot language patch' } else { 'Select the game folder for the language patch (no game copy)' }) }
    $target = Checked $GameFolder
    if (-not (Test-Path -LiteralPath $target -PathType Container) -or (Overlaps $target $packageRoot)) { throw 'Select the game folder and extract the package outside it.' }
    V4Approvals
    V4Payloads $packageRoot $true
    if ((Digest (Confined $packageRoot $package.launcher)) -cne $package.launcher_sha256) { throw 'Launcher hash mismatch.' }
    # The ZIP copy is a reviewable artifact; installation writes the recipient's rendering.
    if ($null -ne $script:selector -and -not (V4Same (Confined $packageRoot $script:selector.file) $script:selector)) { throw 'Language selector integrity mismatch.' }
    GameClosed $target
    V4Engine $target; V4SelectorClear $target; V4Inputs $target 'Install'
    $metadataPath = Confined $target $package.metadata_folder
    $languagePath = Confined $target $languageRelative
    if (Test-Path -LiteralPath $metadataPath) { throw ('This package was already installed into this game folder; nothing overwritten. '+$script:reinstallNote) }
    if (Test-Path -LiteralPath $languagePath) { throw 'Patch metadata or language namespace exists; nothing overwritten.' }
    # Payloads first, then the selector. Removal deletes the selector last, and only when
    # the language folder is gone or empty, so translations never stay without the way back.
    $newFiles = @($payloads | ForEach-Object { [ordered]@{path=$_.path;sha256=$_.sha256;bytes=$_.bytes} })+@(if ($null -ne $script:selector) { [ordered]@{path=$script:selector.path;sha256=$script:selector.sha256;bytes=$script:selector.bytes} })+@(
        [ordered]@{path=$package.launcher;sha256=$package.launcher_sha256;bytes=[IO.FileInfo]::new((Confined $packageRoot $package.launcher)).Length},
        [ordered]@{path=($package.metadata_folder+'/package.json');sha256=$manifestHash;bytes=$manifestBytes.Length},
        [ordered]@{path=($package.metadata_folder+'/renpy-copy.ps1');sha256=$package.installer_sha256;bytes=[IO.FileInfo]::new((Confined $packageRoot 'renpy-copy.ps1')).Length},
        [ordered]@{path=($package.metadata_folder+'/renpy-additive-v4.ps1');sha256=$package.addon_sha256;bytes=[IO.FileInfo]::new((Confined $packageRoot 'renpy-additive-v4.ps1')).Length}
    )
    foreach ($entry in $newFiles) {
        if (Test-Path -LiteralPath (Confined $target $entry.path)) { throw 'A patch destination exists; nothing overwritten.' }
    }
    $created = @(V4CreatedDirectories $target)
    $gameGuard = [RecipientIdentity]::HoldDirectory($target)
    $gameIdentity = [RecipientIdentity]::ReadHandle($gameGuard); $gameGuard.Dispose()
    $generated = @('install-start.json','reviewed-plan.json','install-journal.jsonl','receipt.json','post-check.json') | ForEach-Object { $package.metadata_folder+'/'+$_ }
    $route = if ($script:staticFamily) { 'pilot' } else { 'install' }
    $word = if ($script:staticFamily) { 'PILOT' } else { 'INSTALL' }
    $counts = [ordered]@{scripts=@($inputs | Where-Object { -not (V4Eq $_.role 'compiled_only') }).Count;compiled_only=@($inputs | Where-Object { V4Eq $_.role 'compiled_only' }).Count;archives=$archives.Count;engine_files=$engine.Count;executable=$package.executable.path;unscanned_compiled_scripts=$gaps.unscanned_compiled_scripts}
    $plan = [ordered]@{format_version=4;action='Install';installation_mode='original-additions';target=$target;game_identity=$gameIdentity;manifest_sha256=$manifestHash;runtime_family=$family.id;runtime_family_status=$family.evidence_status;runtime_family_table_version=$family.table_version;runtime_line=$family.runtime_line;installation_route=$route;confirmation=$word;notice=$script:notice;verified_inputs=$counts;approvals=[ordered]@{records=$approvals.records;sha256=$approvals.sha256};created_directories=@($created);files=$newFiles;generated_files=@($generated);game_files_copied=0;original_files_overwritten=$false;backup_policy='No original file is overwritten; no original-file backup is needed.';runtime_policy=$package.runtime_write_scope;retained_metadata=$package.metadata_folder}
    if ($null -ne $script:selector) { $plan['language_selector'] = [ordered]@{path=$script:selector.path;template=$script:selector.template;key='Alt+L';switches=@('untranslated script language',$package.language);switch_back='Alt+L returns to the untranslated script language (Ren''Py language None), not to another translation the game ships or to a language chosen earlier.';runtime_behavior='Unverified: based on engine source only; not yet tested in a running game.';contracts_sha256=$script:selector.contracts_sha256;runtime_sidecar=($script:selector.path+'c');stored_preference='Ren''Py stores the selected language; normal launches use the last choice. Play-Translated.cmd selects the patch language again whenever Ren''Py restarts the game (start, return to the main menu, end of the game), after each load and on replay.'} }
    $planRaw = [Text.UTF8Encoding]::new($false).GetBytes(($plan | ConvertTo-Json -Depth 12 -Compress))
    $planHash = BytesDigest $planRaw
    if ($ReviewOnly) { Write-Output (V4Json @{plan=$plan;sha256=$planHash}); exit 0 }
    if ($script:staticFamily -and -not $Pilot) {
        Write-Output ($plan | ConvertTo-Json -Depth 12)
        throw 'Static runtime family: installation is a pilot on a full copy of the game. Re-run with -Pilot (Install-Pilot.cmd) and type PILOT. Nothing was written.'
    }
    if ($ReviewedPlanSha256 -and $ReviewedPlanSha256 -cne $planHash) { throw 'Reviewed plan changed; review again.' }
    # A static family always needs the typed PILOT word, also with a reviewed plan hash.
    if ($script:staticFamily -or -not $ReviewedPlanSha256) {
        Write-Output ($plan | ConvertTo-Json -Depth 12)
        $prompt = if ($script:staticFamily) { 'PILOT installation into a full COPY of the game. Type PILOT' } else { 'Review the file plan above. Type INSTALL' }
        if (-not (V4Eq (Read-Host $prompt) $word)) { throw 'Operation not approved; nothing written.' }
        ForgetGameCheck
    }
    NeedDirectory $target
    if ([RecipientIdentity]::ReadHandle($script:directoryGuards[$target]) -cne $gameIdentity) { throw 'Game directory changed after review.' }
    GameClosed $target
    V4Engine $target; V4SelectorClear $target; V4Inputs $target 'Install'
    if ((Test-Path -LiteralPath $metadataPath) -or (Test-Path -LiteralPath $languagePath)) { throw 'A destination appeared after review.' }
    foreach ($entry in $newFiles) {
        if (Test-Path -LiteralPath (Confined $target $entry.path)) { throw 'A destination appeared after review.' }
    }
    if (-not (V4Eq (@(V4CreatedDirectories $target) -join '|') (@($created) -join '|'))) { throw 'A destination appeared after review.' }
    # Folders, journal and the two immutable proofs come first. A failure before both
    # proofs exist leaves no removable receipt, so this run's additions are undone.
    $directories = @(); $made = [Collections.Generic.List[object]]::new(); $proofs = @()
    $journalPath = Confined $target ($package.metadata_folder+'/install-journal.jsonl')
    $journalIdentity = $null
    $receiptPath = $package.metadata_folder+'/receipt.json'
    try {
        foreach ($relative in @($created)) {
            $path = Confined $target $relative
            [RecipientIdentity]::NewDirectory($path); NeedDirectory $path
            $identity = [RecipientIdentity]::ReadHandle($script:directoryGuards[$path])
            $made.Add(@($path,$identity,$relative))
            $directories += [ordered]@{path=$relative;identity=$identity}
        }
        foreach ($pair in @(@($metadataPath,$package.metadata_folder),@($languagePath,$languageRelative))) {
            NeedDirectory ([IO.Path]::GetDirectoryName($pair[0])); [RecipientIdentity]::NewDirectory($pair[0]); NeedDirectory $pair[0]
            $made.Add(@($pair[0],[RecipientIdentity]::ReadHandle($script:directoryGuards[$pair[0]]),$pair[1]))
        }
        $script:journalStream = [IO.File]::Open($journalPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::Read)
        $journalIdentity = [RecipientIdentity]::ReadHandle($script:journalStream.SafeFileHandle)
        $familyRecord = [ordered]@{id=$family.id;evidence_status=$family.evidence_status;table_version=$family.table_version}
        $receipt = [ordered]@{format_version=4;status='installing';target=$target;game_identity=$gameIdentity;package_id=$package.package_id;manifest_sha256=$manifestHash;reviewed_plan_sha256=$planHash;reviewed_plan_file_sha256=(BytesDigest $planRaw);language_identity=([RecipientIdentity]::ReadHandle($script:directoryGuards[$languagePath]));metadata_identity=([RecipientIdentity]::ReadHandle($script:directoryGuards[$metadataPath]));runtime_family=$familyRecord;installation_route=$route;pilot_acknowledged=[bool]$Pilot;approvals=[ordered]@{records=$approvals.records;sha256=$approvals.sha256};notice=$script:notice;directories=@($directories);files=@()}
        $start = [Text.UTF8Encoding]::new($false).GetBytes(([ordered]@{target=$target;game_identity=$gameIdentity;package_id=$package.package_id;manifest_sha256=$manifestHash;reviewed_plan_sha256=$planHash;runtime_family=$family.id;runtime_family_status=$family.evidence_status;installation_route=$route} | ConvertTo-Json -Compress))
        $receipt.installation_start_sha256 = BytesDigest $start
        $proofs += V4WriteNew ($package.metadata_folder+'/install-start.json') $start
        $proofs += V4WriteNew ($package.metadata_folder+'/reviewed-plan.json') $planRaw
    } catch {
        $failure = $_
        $retained = @(V4Rollback $made $proofs $journalPath $journalIdentity)
        if ($retained.Count) { Write-Warning ('The installation start failed; these new entries could not be removed and are not owned by a receipt (a kept install-journal.jsonl lists the kept files): '+($retained -join ', ')) }
        throw $failure
    }
    $receipt.files = @($proofs)
    try {
        foreach ($entry in $newFiles) {
            GameClosed $target
            if ($null -ne $script:selector -and (V4Eq $entry.path $script:selector.path)) { $raw = $script:selectorBytes }
            else {
                $source = if ($script:payloadPaths.Contains([RenpyInputsV4]::Lower($entry.path))) { Confined $packageRoot ('payload/'+$entry.path) } elseif (V4Eq $entry.path $package.launcher) { Confined $packageRoot $package.launcher } else { Confined $packageRoot ([IO.Path]::GetFileName($entry.path)) }
                if ([IO.FileInfo]::new($source).Length -ne $entry.bytes) { throw 'Package size changed after review.' }
                $raw = [IO.File]::ReadAllBytes($source)
            }
            if ($raw.Length -ne $entry.bytes -or (BytesDigest $raw) -cne $entry.sha256) { throw 'Package changed after review; incomplete additions retained.' }
            $receipt.files += V4WriteNew $entry.path $raw
        }
        # The receipt is written before the post-check, so an interrupted or failed check
        # still leaves an ownership record that Remove.cmd accepts. Play-Translated also
        # needs post-check.json with status 'verified' for this receipt.
        $receipt.status = 'installed'
        $receiptRecord = V4WriteNew $receiptPath ([Text.UTF8Encoding]::new($false).GetBytes(($receipt | ConvertTo-Json -Depth 12)))
    } catch {
        # Record what was written so Remove.cmd can remove these owned additions.
        $failure = $_
        $null = V4Incomplete $receipt $receiptPath
        throw $failure
    }
    $verified = $true; $problem = ''
    try { V4Engine $target; V4Inputs $target 'Installed'; V4Payloads $target $false; V4SelectorInstalled $target }
    catch { $verified = $false; $problem = $_.Exception.Message }
    $check = [ordered]@{format_version=4;status=$(if ($verified) { 'verified' } else { 'failed' });receipt_sha256=$receiptRecord.sha256;problem=$problem}
    try { $null = V4WriteNew ($package.metadata_folder+'/post-check.json') ([Text.UTF8Encoding]::new($false).GetBytes(($check | ConvertTo-Json -Depth 4))) }
    catch {
        # A partly written check must not stand in for a missing one.
        $kept = V4DropPending
        if ($null -ne $kept) { Write-Warning ('A partly written post-installation check stays: '+$kept.path+'.') }
        throw ('The post-installation check could not be recorded; the patch is not launchable. Run Remove.cmd. '+$script:reinstallNote+' '+$_.Exception.Message)
    }
    if (-not $verified) { throw ('The post-installation check failed; the patch is not launchable. Run Remove.cmd to remove the owned additions. '+$script:reinstallNote+' '+$problem) }
    Write-Output (V4Json ([ordered]@{status='installed';target=$target;installation_mode='original-additions';runtime_family=$family.id;runtime_family_status=$family.evidence_status;installation_route=$route;game_files_copied=0;original_files_overwritten=$false;game_started=$false;receipt=$receiptPath}))
    exit 0
} finally {
    if ($null -ne $script:journalStream) { $script:journalStream.Dispose() }
    foreach ($handle in $script:directoryGuards.Values) { $handle.Dispose() }
}
