# Windows PowerShell 5.1. Use an idle LM Studio server on loopback.
param([switch]$Full, [int]$StudioPort = 1234, [string]$Models, [string]$Draft, [string]$Key, [string]$DraftKey)
if (!$Full) { Write-Host 'First look takes at most 25 minutes of testing after setup and downloads.' }
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = $PSScriptRoot
$lms = "$HOME\.lmstudio\bin\lms.exe"
if (!(Test-Path -LiteralPath $lms)) { $lms = (Get-Command lms.exe).Source }
if (!$Models) {
    $settings = "$HOME\.lmstudio\settings.json"
    if (Test-Path $settings) { $Models = (Get-Content $settings -Raw | ConvertFrom-Json).downloadsFolder }
    if (!$Models) { $Models = "$HOME\.lmstudio\models" }
}
$files = @(Get-ChildItem -LiteralPath $Models -Filter *.gguf -File -Recurse |
    Where-Object FullName -Match 'muse.*glimmer.*1[._-]5.*30b')
$main = @($files | Where-Object { $_.Name -notmatch 'dflash|assistant|mmproj|draft' })
if ($main.Count -ne 1) { throw 'Point -Models at one Muse 1.5 30B GGUF folder.' }
$model = $main[0].FullName
$catalog = & $lms ls --json | Out-String | ConvertFrom-Json
if (!$Key) {
    $matchesByFile = @($catalog | Where-Object { $_.path -and (Split-Path $_.path -Leaf) -eq $main[0].Name })
    if ($matchesByFile.Count -eq 1) { $Key = $matchesByFile[0].modelKey }
    if (!$Key) { $Key = $main[0].Name }
}
if (!$Draft) {
    $small = @($files | Where-Object FullName -Match 'dflash[-_ ]?2')
    if ($small.Count -eq 1) { $Draft = $small[0].FullName }
}
if (!$Draft) { throw 'Supply -Draft with the matching DFlash-2 GGUF.' }
$Draft = (Get-Item -LiteralPath $Draft).FullName
if (!$DraftKey) {
    $leaf = [IO.Path]::GetFileName($Draft)
    $entry = @($catalog | Where-Object { $_.path -and (Split-Path $_.path -Leaf) -eq $leaf })
    if ($entry.Count -eq 1) { $DraftKey = $entry[0].modelKey }
    if (!$DraftKey) { $DraftKey = $leaf }
}
$studioHelp = & $lms load --help | Out-String
$draftFlag = [regex]::Match($studioHelp,'(?<!\S)--(?:draft-model|draft|speculative-model)(?=[ =,\s])').Value
$studio = "http://127.0.0.1:$StudioPort"
function Read-Tool([string]$program, [string]$options) {
    $info = [Diagnostics.ProcessStartInfo]::new($program,$options)
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $child = [Diagnostics.Process]::Start($info)
    try {
        $output = $child.StandardOutput.ReadToEndAsync()
        $errors = $child.StandardError.ReadToEndAsync()
        if (!$child.WaitForExit([math]::Min(15000,(Remaining)))) { throw 'Time limit' }
        if ($child.ExitCode) { throw 'Tool failed' }
        $text = $output.GetAwaiter().GetResult()
        if ($options -eq '--help') { $text += $errors.GetAwaiter().GetResult() }
        return $text
    } finally {
        if (!$child.HasExited) { $child.Kill() }
        $child.Dispose()
    }
}
function Check-Idle {
    $loaded = Read-Tool $lms 'ps --json' | ConvertFrom-Json
    if ($loaded.Count) { throw 'Use an idle LM Studio instance.' }
    Invoke-RestMethod -UseBasicParsing -Uri "$studio/v1/models" -TimeoutSec 5 | Out-Null
}
$results = @()
$version = 'latest'
if (Test-Path "$root\results.json") {
    $results = Get-Content "$root\results.json" -Raw | ConvertFrom-Json
    $tag = @($results)[0].build
    if ($tag -notmatch '^b\d+$') { throw 'Invalid checkpoint.' }
    $version = "tags/$tag"
}
if ($Full -and !$results) { throw 'Run the first look before -Full.' }
$release = Invoke-RestMethod -UseBasicParsing -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/$version"
if ($release.tag_name -notmatch '^b\d+$') { throw 'Invalid build.' }
$bins = @{}
$pending = @()
foreach ($kind in 'vulkan','(rocm|hip)') {
    $asset = $release.assets | Where-Object name -Match "-bin-win-$kind.*-x64\.zip$" |
        Sort-Object name -Descending | Select-Object -First 1
    if (!$asset -or $asset.digest -notmatch '^sha256:[a-f0-9]{64}$' -or
        $asset.browser_download_url -notmatch '^https://github\.com/ggml-org/llama\.cpp/releases/download/b\d+/[\w.-]+\.zip$') {
        throw "Missing verified $kind build."
    }
    $zip = Join-Path $root ([IO.Path]::GetFileName($asset.browser_download_url))
    $bins[$kind] = $zip
    if (!(Test-Path -LiteralPath $zip) -or "sha256:$((Get-FileHash -LiteralPath $zip).Hash)" -ne $asset.digest) {
        Write-Host "$($asset.browser_download_url)  $($asset.size) bytes"
        $pending += $asset
    }
}
if ($pending.Count -and (Read-Host 'Download these builds? Type yes') -ne 'yes') { return }
foreach ($asset in $pending) {
    $zip = Join-Path $root ([IO.Path]::GetFileName($asset.browser_download_url))
    Invoke-WebRequest $asset.browser_download_url -UseBasicParsing -OutFile "$zip.part"
    if ("sha256:$((Get-FileHash -LiteralPath "$zip.part").Hash)" -ne $asset.digest) { throw 'Bad download.' }
    Move-Item -LiteralPath "$zip.part" -Destination $zip -Force
}
foreach ($kind in @($bins.Keys)) {
    $zip = $bins[$kind]
    Expand-Archive -LiteralPath $zip -DestinationPath "$zip.dir" -Force
    $bins[$kind] = (Get-ChildItem -LiteralPath "$zip.dir" -Recurse -Filter llama-server.exe | Select-Object -First 1).FullName
}

function Measure-Turn([string]$case, [string]$prompt, [int]$limit) {
    $body = @{ model='trial'; temperature=0; prompt=$prompt; max_tokens=$limit; stream=$true
               stream_options=@{include_usage=$true} }
    if ($engine -eq 'Studio' -and $n -and !$draftFlag) { $body.draft_model = $DraftKey }
    $body = $body | ConvertTo-Json -Compress
    $req = [Net.WebRequest]::Create("$url/v1/completions")
    $state.request = $req
    $req.Proxy = $null
    $req.Method = 'POST'
    $req.Timeout = $req.ReadWriteTimeout = [math]::Min(300000,(Remaining))
    $req.ContentType = 'application/json'
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)
    $req.ContentLength = $bytes.Length
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $first = $usage = $null
    $accepted = 0
    $complete = $false
    $reply = ''
    try {
        $out = $req.GetRequestStream()
        $out.Write($bytes,0,$bytes.Length)
        $out.Close()
        $reader = [IO.StreamReader]::new($req.GetResponse().GetResponseStream())
        while ($null -ne ($line = $reader.ReadLine())) {
            if ($line -eq 'data: [DONE]') { $complete = $true; break }
            if (!$line.StartsWith('data:')) { continue }
            $event = $line.Substring(5) | ConvertFrom-Json
            if ($event.usage) { $usage = $event.usage }
            foreach ($count in @($event.timings.draft_n_accepted, $event.stats.accepted_draft_tokens_count,
                $event.usage.accepted_draft_tokens_count, $event.usage.draft_n_accepted)) {
                if ([long]$count -gt $accepted) { $accepted = [long]$count }
            }
            if ($event.choices.Count -and $event.choices[0].text) {
                if ($null -eq $first) { $first = $clock.Elapsed.TotalMilliseconds }
                $reply += $event.choices[0].text
                $last = $clock.Elapsed.TotalMilliseconds
            }
        }
    } finally { $req.Abort(); $state.request = $null }
    if (!$complete -or !$usage.prompt_tokens -or !$usage.completion_tokens -or !$reply) { throw 'Missing stream metrics.' }
    $rate = $null
    if ($last -gt $first) { $rate = [math]::Round(1000*($usage.completion_tokens-1)/($last-$first),2) }
    $row = [ordered]@{case=$case; accepted=$accepted; input=[int]$usage.prompt_tokens; output=[int]$usage.completion_tokens
        firstMs=[int]$first; totalMs=$clock.ElapsedMilliseconds; tokensSec=$rate}
    if ($case -eq 'edit') { $row.correct = $reply.Replace("`r","").Trim() -ceq $source.Replace('return 12','return 42').Trim() }
    [pscustomobject]$row
}

# Fixed field notes from a fictional island survey. No local documents are read.
$notes = @'
North ferry|The first boat arrived empty because everyone was waiting at the old pier.|Paint an arrow on the road and move the timetable before Friday.
Signal hill|After three days of fog we finally saw both towers at once.|Take the brass compass uphill again and check the bearing at noon.
Mill lane|Water running under the gate froze hard enough to lift the paving stones.|Leave room beside the drain for a narrow strip of gravel.
Village bakery|The ovens were cold by dawn and the loaves had barely risen.|Check the meter to see when the power came back on.
East beach|Two children found a wooden crate half buried under the kelp.|Send the shipping mark to the mainland office for identification.
Low bridge|A delivery van lost its mirror trying to pass a tractor on the bend.|Mark a waiting place on the wider side of the river.
School yard|The new shelter kept the rain out but amplified every sound from the playground.|Hang a curtain across the open end for the next concert.
West marsh|We counted twenty nesting pairs before the incoming tide covered the path.|Compare the count with last spring and keep dogs away until June.
Market square|A loose cable caught the corner of a stall as the wind turned south.|Move the fruit sellers closer to the wall during bad weather.
Quarry pool|The water looked clear from above but a pale cloud rose whenever the bucket touched bottom.|Label each sample with its depth and keep the lids dry.
Old orchard|Three trees along the boundary flowered a fortnight ahead of the others.|Collect cuttings in winter and note which grafts survive.
Harbour office|Someone had entered the same shipment twice under different spellings of the captain's name.|Reconcile the ledger against the original customs slips.
Clock tower|The bell struck eleven just as the post office opened at nine.|Check the weight and chain before adjusting the hands.
Garden steps|A thin line of ants led from the seed store to a crack in the plaster.|Transfer the grain into glass jars and seal the gap.
Boat shed|All the smaller oars fit the green dinghy but none fit the blue one.|Measure the sockets and order two matching pairs.
Cedar point|Lightning split the tallest tree and scattered branches across the footpath.|Take the inland trail until the crew has cleared the ridge.
Library|Salt air curled the edges of the maps nearest the window.|Store the originals flat and display photographs in their place.
South meadow|The hay was dry on top and warm underneath when we turned it over.|Spread the bales apart and check them again this evening.
Station road|Several visitors missed the last bus while looking for somewhere to buy tickets.|Put a fare notice beside the stop and explain that drivers take cash.
Stone barn|Rain dripped onto the workbench through a hole no wider than a pencil.|Cover the tools before anyone climbs onto the roof.
Raven cliff|A pair of black birds followed us for the entire climb and disappeared at the summit.|Look for a nest from the opposite slope with binoculars.
Waterworks|Pressure dropped in the upper village whenever the laundry filled its tanks.|Schedule a second reading halfway through the morning wash.
Fish market|The ice melted before the auction ended and the floor became dangerously slippery.|Clear the channel behind the sorting tables.
Canal lock|The lower gate would only open after two people leaned on the beam together.|Inspect the hinge while the basin is empty.
Railway cut|Wild thyme has begun to grow in the cracks between the abandoned sleepers.|Photograph the plants before the summer clearing starts.
Customs house|The last page of the register was stuck to the inside of the cover.|Ask the archivist to separate the sheets without tearing them.
Wind farm|One mast gave a steady whistle that could be heard from the cottages below.|Record its pitch at several wind speeds.
South pier|A mooring line had worn a deep groove into the edge of the decking.|Fit a roller before the fishing fleet returns.
Beacon rock|The beam was visible from the channel but vanished behind the new warehouse on the western approach.|Plot the blind sector on a fresh chart.
Post office|A mailbag arrived on the last crossing with the address labels washed clean away.|Sort the letters under the lamp and send a list of missing parcels to headquarters.
River mouth|Fresh reeds have taken root in a patch of mud where we measured a deep channel last year.|Ask the pilot to check the depth once more at low tide.
Old inn|Every guest in the rooms above the kitchen heard the pipes knock just after midnight.|Test the valves together and see whether the noise returns.
South ridge|A single birch survived the fire and now shades a stand of tiny seedlings.|Tie a piece of cloth to the fence so the mowing crew can see them.
Ferry cafe|The windows steamed up completely when the passengers came inside to escape a shower.|Clear the upper vents and leave the fan running until the benches dry.
Landing strip|A flock of geese settled on the grass and refused to move when the tractor approached.|Tell the airfield manager to inspect the runway before the next arrival.
Museum|We found a pencilled date behind the frame of the harbour painting while preparing the exhibition.|Check the artist's letters for a reference to the storm that winter.
Broad valley|The sheep crossed the stream at a shallow bend nearly a mile above the usual ford.|Warn the farmer that the wire has come loose near the footbridge.
Church lane|On the way back we noticed a broken tile balanced on the very edge of the roof.|Keep the side entrance closed until the carpenter arrives with a ladder.
Clifftop path|An old sign still points towards the lookout although the steps have fallen into the sea.|Turn the sign around and add a warning beside the picnic benches.
Green farm|We helped load the last sacks of potatoes onto the cart before the road became too muddy.|Send a dry pair of boots with the driver on his next trip.
Observatory|A bank of cloud hid the northern sky for hours before a gap opened above the headland.|Develop the final plate first and compare it with the chart in the drawer.
Lighthouse|At dusk the keeper brought out a notebook containing thirty years of weather observations.|Make a copy for the school and return the book before winter.
'@ -split '\r?\n'
$code = @'
from dataclasses import dataclass
from datetime import date

@dataclass(frozen=True)
class Visit:
    day: int
    place: str
    report: str
    action: str
    hours: float

def pending(visits, closed):
    for visit in sorted(visits, key=lambda v: (v.day, v.place)):
        if visit.place not in closed:
            yield visit

def workload(visits):
    totals = {}
    for visit in visits:
        totals[visit.day] = totals.get(visit.day, 0) + visit.hours
    return totals

survey = [
'@
$journal = ''
$i = 0
foreach ($note in $notes) {
    $place,$report,$action = $note.Split('|')
    $i++
    if ($i -le 34) { $code += [string][char]10 + "    Visit($i, ""$place"", ""$report"", ""$action"", $($i%7+1))," }
    $journal += "On day $i we visited $place. $report $action" + [char]10
}
$code += [string][char]10 + ']' + [string][char]10 + '# Group these visits by week and print the three busiest weeks.' + [char]10
function Work {
    $unit = ' data'
    if ($Full -or !$n) { Measure-Turn read8k ('Read A.' + $unit*8192 + ' End:') 1 }
    if ($Full) { Measure-Turn read30k ('Read B.' + $unit*30720 + ' End:') 1 }
    $limit = if ($Full) { 256 } else { 192 }
    Measure-Turn code2k $code $limit
    if ($Full) {
        $book = (1..8 | ForEach-Object { $journal.Replace('day ',"Season $_ day ") }) -join [char]10
        Measure-Turn prose16k ($book + ' Write a story about the keeper. Once') $limit
    } else {
        Measure-Turn prose2k ($journal + ' Write a story about the keeper. Once') $limit
    }
    $source = (1..24 | ForEach-Object { "def item$_(): return $_" }) -join [char]10
    Measure-Turn edit ("Return this file only, changing return 12 to return 42." + [string][char]10 + $source + [char]10) 512
    if (!$Full) { return }
    foreach ($delay in 0,60) {
        $prefix = "Review $delay." + $unit*30720
        Measure-Turn "prime$delay" $prefix 1
        if ($delay) { Start-Sleep $delay }
        Measure-Turn "next$delay" ($prefix + ' Summarize this in one sentence.') 64
    }
    $history = 'Fix a failing parser. Suggest one next test.'
    foreach ($i in 1..12) {
        $history += " Step $i. Test failed on input $i. Next test:"
        Measure-Turn "agent$i" $history 64
        $history += " Run parse($i)."
    }
}

function Remaining {
    $left = [long]$budget - $elapsed.ElapsedMilliseconds
    if ($left -le 0) { throw 'Time limit' }
    return [int][math]::Min($left,[long]2147483647)
}
function Studio-Size {
    $loaded = Read-Tool $lms 'ps --json' | ConvertFrom-Json
    $entry = $loaded | Where-Object identifier -eq trial | Select-Object -First 1
    foreach ($value in @($entry.sizeBytes, $entry.size_bytes, $entry.sizeBytesOnDisk)) {
        if ([long]$value -gt 0) { return [long]$value }
    }
    $list = Invoke-RestMethod -UseBasicParsing -Uri "$studio/api/v1/models" -TimeoutSec 5
    $entry = $list.models | Where-Object { 'trial' -in $_.loaded_instances.id } | Select-Object -First 1
    if (!$entry.size_bytes) { throw 'Unknown Studio size' }
    return [long]$entry.size_bytes
}
function Check-Flags($flags, [string]$helpText) {
    foreach ($flag in $flags) {
        if ($flag.StartsWith('-') -and $helpText -notmatch "(?<![\w-])$flag(?![\w-])") {
            throw "Missing $flag"
        }
    }
}
function Server-Flags {
    $helpText = Read-Tool $exe '--help'
    $flags = @('-m', ('"' + $model + '"'), '--offline','--no-ui','--alias','trial','-c','32768',
        '-np','1','-ngl','999','--host','127.0.0.1','--port',"$port")
    foreach ($optional in '--no-mmap','--no-mmproj') {
        if ($helpText -match "(?<![\w-])$optional(?![\w-])") { $flags += $optional }
    }
    if ($n) {
        $type = [regex]::Match($helpText,'\bdraft-dflash2\b|\bdraft-dflash\b').Value
        if ($helpText -match '\bdraft-dflash2\b') { $type = 'draft-dflash2' }
        if (!$type) { throw 'Missing draft-dflash2 or draft-dflash' }
        $flags += @('--spec-type',$type,'--spec-draft-model',('"' + $Draft + '"'),'--spec-draft-n-max',"$n")
    }
    Check-Flags $flags $helpText
    return $flags
}
function Run-Case([string]$item, [int]$round) {
    $engine,$cap = $item.Split(':')
    $n = [int]$cap
    $id = "$round/$item"
    if ($results | Where-Object { $_.id -eq $id -and $_.ok }) { return }
    if ($elapsed.ElapsedMilliseconds -ge $budget) { return }
    Write-Host $id
    $proc = $null
    $owned = $false
    $state = [hashtable]::Synchronized(@{stop=$false; peak=0; request=$null})
    $meter = [PowerShell]::Create()
    $null = $meter.AddScript({
        param($state,$elapsed,$budget)
        while (!$state.stop) {
            if ($elapsed.ElapsedMilliseconds -ge $budget -and $state.request) {
                $state.request.Abort()
            }
            $values = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -OperationTimeoutSec 2
            foreach ($v in $values) {
                if ($v.DedicatedUsage -gt $state.peak) { $state.peak = $v.DedicatedUsage }
            }
            Start-Sleep -Milliseconds 250
        }
    }).AddArgument($state).AddArgument($elapsed).AddArgument($budget)
    $job = $meter.BeginInvoke()
    $run = [ordered]@{elapsedMs=0; id=$id; build=$release.tag_name; round=$round; engine=$engine; guesses=$n
        ok=$false; peakMiB=$null; bytes=$null; turns=@(); status='Failed'; score=$null; accepted=0}
    $started = $elapsed.ElapsedMilliseconds
    $log = Join-Path $root ([IO.Path]::GetRandomFileName())
    try {
        Check-Idle
        if ($engine -eq 'Studio') {
            $url = $studio
            $flags = @('load',('"' + $Key + '"'),'--identifier','trial','--context-length','32768','--gpu','max')
            if ($n -and $draftFlag) { $flags += @($draftFlag,('"' + $DraftKey + '"')) }
            Check-Flags $flags $studioHelp
            $null = Remaining
            $owned = $true
            $proc = Start-Process $lms -ArgumentList $flags -NoNewWindow -PassThru
            if (!$proc.WaitForExit((Remaining))) { throw 'Time limit' }
            if ($proc.ExitCode) { throw 'Studio load failed' }
            $run.bytes = Studio-Size
        } else {
            $run.bytes = $main[0].Length
            $kind = if ($engine -eq 'HIP') { '(rocm|hip)' } else { 'vulkan' }
            $exe = $bins[$kind]
            $port = Get-Random -Minimum 20000 -Maximum 49000
            $url = "http://127.0.0.1:$port"
            $flags = Server-Flags
            $proc = Start-Process $exe -ArgumentList $flags -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardError $log
            for ($wait=0; $wait -lt 180; $wait++) {
                $null = Remaining
                if ($proc.HasExited) { throw 'Server stopped' }
                try { Invoke-RestMethod -UseBasicParsing -Uri "$url/health" -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep 1 }
            }
            if ($wait -eq 180 -or $proc.HasExited) { throw 'Server unavailable' }
        }
        $run.turns = @(Work)
        $null = Remaining
        if (!$state.peak) { throw 'No GPU counter' }
        $run.accepted = [int]($run.turns | Measure-Object accepted -Sum).Sum
        if ($n -and !$run.accepted -and $engine -ne 'Studio') {
            $match = Select-String -LiteralPath $log -Pattern '(?:accepted\s+([1-9]\d*)/\d+ draft tokens|draft_n_accepted\s*[:=]\s*([1-9]\d*))' | Select-Object -First 1
            if ($match) { $run.accepted = [int]$match.Matches[0].Groups[1].Value + [int]$match.Matches[0].Groups[2].Value }
        }
        if ($n -and !$run.accepted) { throw 'No accepted guesses' }
        $writing = @($run.turns | Where-Object case -Match '^(code|prose|edit)')
        if ($writing.Count -ne 3 -or ($writing | Where-Object { $_.output -lt 2 })) { throw 'Incomplete writing' }
        $run.score = 1000 * ($writing | Measure-Object output -Sum).Sum / ($writing | Measure-Object totalMs -Sum).Sum
        $run.status = 'OK'
        $run.ok = $true
    } catch {
        $why = $_.Exception.Message
        if ($why -match '^(Missing -[-a-z0-9]+|Missing draft-dflash2 or draft-dflash|Time limit|Studio load failed|No accepted guesses|Unknown Studio size|No GPU counter|Server stopped|Server unavailable|Incomplete writing|Missing stream metrics\.)$') {
            $run.status = "Failed: $why"
        }
        Write-Warning "$id failed. $why"
    } finally {
        $state.stop = $true
        if ($proc -and !$proc.HasExited) { $proc.Kill(); $proc.WaitForExit() }
        if ($owned) {
            $unload = Start-Process $lms -ArgumentList 'unload trial' -NoNewWindow -PassThru
            if (!$unload.WaitForExit(5000)) { $unload.Kill(); Write-Warning 'Check that trial was unloaded.' }
        }
        elseif (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log }
        $meter.Dispose()
        if ($state.peak) { $run.peakMiB = [math]::Ceiling($state.peak/1MB) }
    }
    $run.elapsedMs = $elapsed.ElapsedMilliseconds - $started
    $script:results = @($results | Where-Object id -ne $id) + @([pscustomobject]$run)
    ConvertTo-Json -InputObject @($results) -Depth 6 | Set-Content "$root\results.tmp" -Encoding UTF8
    Move-Item "$root\results.tmp" "$root\results.json" -Force
}

function Ranked {
    $results | Where-Object { $_.round -eq 0 -and $_.ok } | Sort-Object score -Descending
}
function Show-Results {
    $table = foreach ($r in $results) {
        $mode = if (!$r.guesses) { 'Stock' } elseif ($r.engine -eq 'Studio') { 'Draft' } else { $r.guesses }
        $edit = $r.turns | Where-Object case -eq edit
        [pscustomobject]@{Round=$r.round; Engine=$r.engine; Mode=$mode; ModelBytes=$r.bytes
            Read8kMs=($r.turns | Where-Object case -eq read8k).totalMs
            CodeTPS=($r.turns | Where-Object case -eq code2k).tokensSec
            ProseTPS=($r.turns | Where-Object case -like 'prose*').tokensSec
            EditMs=$edit.totalMs; Exact=$edit.correct; Accepted=$r.accepted
            PeakMiB=$r.peakMiB; WriteTPS=[math]::Round([double]$r.score,2); Status=$r.status}
    }
    $summary = $table | Format-Table -AutoSize | Out-String -Width 240
    $rank = @(Ranked)
    $best = $rank | Select-Object -First 1
    $ref = $rank | Where-Object engine -eq Studio | Select-Object -First 1
    $other = $rank | Where-Object engine -ne Studio | Select-Object -First 1
    $line = 'Too few verified runs to compare with LM Studio.'
    if ($ref -and $other) {
        $versus = if ($best.engine -eq 'Studio') { $other } else { $ref }
        $gain = [math]::Round(100 * ($best.score / $versus.score - 1),1)
        $line = "In the first look, $(Label $best) wrote fastest, $gain% faster than $(Label $versus) including prompt time."
    }
    if ($Full) {
        $details = foreach ($r in ($results | Where-Object round -gt 0)) {
            foreach ($t in $r.turns) {
                [pscustomobject]@{Round=$r.round; Setting=(Label $r); Task=$t.case; Input=$t.input
                    Output=$t.output; FirstMs=$t.firstMs; TotalMs=$t.totalMs; TokensSec=$t.tokensSec}
            }
        }
        $summary += $details | Format-Table -AutoSize | Out-String -Width 180
    }
    Write-Host $summary
    Write-Host $line
    @($summary,$line) | Set-Content "$root\table.txt"
}
function Label($r) {
    $name = if ($r.engine -eq 'Studio') { 'LM Studio' } else { $r.engine }
    if (!$r.guesses) { return "$name without guesses" }
    if ($r.engine -eq 'Studio') { return "$name with a draft" }
    return "$name with $($r.guesses) guesses"
}
$elapsed = [Diagnostics.Stopwatch]::StartNew()
if (!$Full) {
    $budget = 1485000
    Run-Case Studio:0 0
    Run-Case Vulkan:0 0
    Run-Case HIP:0 0
    Run-Case Studio:-1 0
    $fast = Ranked | Where-Object { $_.engine -ne 'Studio' -and !$_.guesses } | Select-Object -First 1
    if ($fast) {
        foreach ($cap in 3,5,7,10,15) { Run-Case "$($fast.engine):$cap" 0 }
    }
    if ($elapsed.ElapsedMilliseconds -ge $budget) { Write-Host 'Time limit reached. Restart to continue.' }
} else {
    $budget = [long]::MaxValue
    $pair = @(Ranked | Select-Object -First 2)
    if ($pair.Count -lt 2) { throw 'Finish two successful first look settings before -Full.' }
    $estimate = 0
    foreach ($r in $pair) {
        $stock = Ranked | Where-Object { $_.engine -eq $r.engine -and !$_.guesses } | Select-Object -First 1
        $read = ($stock.turns | Where-Object case -eq read8k).totalMs
        # Three 30K reads, longer prose, twelve steps and one minute idle per round.
        if (!$read) { $read = ($r.turns | Where-Object case -eq code2k).firstMs * 4 }
        $estimate += 2 * ($r.elapsedMs + 14*$read + 1000*1024/$r.score + 60000)
    }
    Write-Host "Two rounds should take about $([math]::Ceiling($estimate/60000)) minutes for $(Label $pair[0]) and $(Label $pair[1])."
    foreach ($round in 1,2) {
        if ($round -eq 2) { [array]::Reverse($pair) }
        foreach ($r in $pair) { Run-Case "$($r.engine):$($r.guesses)" $round }
    }
}
Show-Results
