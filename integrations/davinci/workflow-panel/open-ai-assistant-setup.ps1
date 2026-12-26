param([string]$PackageRoot = "$env:LOCALAPPDATA\SIO Video Assistant")
$ErrorActionPreference = 'Stop'
$logPath = Join-Path $env:TEMP 'sio-ai-assistant-setup.log'
$sioHwnd = [IntPtr]::Zero
$panelCoveredMenu = $false
$wasMaximized = $false
Set-Content -LiteralPath $logPath -Value ('Started ' + (Get-Date -Format o)) -Encoding UTF8

try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class SioKeyboard {
    [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
    public struct POINT { public int X; public int Y; }
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    public static IntPtr RootAt(int x, int y) {
        return GetAncestor(WindowFromPoint(new POINT {X=x, Y=y}), 2);
    }
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extraInfo);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int maxCount);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    public static IntPtr FindWindow(uint processId, string title) {
        IntPtr found = IntPtr.Zero;
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            uint owner = 0;
            GetWindowThreadProcessId(hWnd, out owner);
            if (owner != processId) return true;
            StringBuilder text = new StringBuilder(512);
            GetWindowText(hWnd, text, text.Capacity);
            if (String.Equals(text.ToString(), title, StringComparison.Ordinal)) {
                found = hWnd;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }
}
'@

    function Get-WindowProcessId([IntPtr] $windowHandle) {
        $processId = [uint32]0
        [void][SioKeyboard]::GetWindowThreadProcessId($windowHandle, [ref]$processId)
        return [int]$processId
    }

    function Find-ResolveElement([string] $name, [int] $processId) {
        $nameCondition = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::NameProperty,
            $name
        )
        $processCondition = [System.Windows.Automation.PropertyCondition]::new(
            [System.Windows.Automation.AutomationElement]::ProcessIdProperty,
            $processId
        )
        $conditions = [System.Windows.Automation.Condition[]]@($nameCondition, $processCondition)
        $condition = [System.Windows.Automation.AndCondition]::new($conditions)
        $root = [System.Windows.Automation.AutomationElement]::RootElement
        return $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition)
    }

    function Wait-ForResolveElement([string] $name, [int] $processId, [int] $timeoutMs) {
        $deadline = [DateTime]::UtcNow.AddMilliseconds($timeoutMs)
        while ([DateTime]::UtcNow -lt $deadline) {
            try {
                $element = Find-ResolveElement $name $processId
                if ($element -and -not $element.Current.IsOffscreen) { return $element }
            }
            catch {
                Add-Content -LiteralPath $logPath -Value ('UI Automation lookup retry: ' + $_.Exception.Message) -Encoding UTF8
            }
            Start-Sleep -Milliseconds 200
        }
        return $null
    }

    function Wait-ForResolveElementToClose([string] $name, [int] $processId) {
        while ($true) {
            try {
                $element = Find-ResolveElement $name $processId
                if (-not $element -or $element.Current.IsOffscreen) { return }
            }
            catch {
                return
            }
            Start-Sleep -Milliseconds 250
        }
    }

    function Restore-SioPanel([IntPtr] $windowHandle) {
        if ($windowHandle -eq [IntPtr]::Zero) { return }
        # Change z-order only. SW_RESTORE would unmaximize the panel.
        $flags = 0x0001 -bor 0x0002 -bor 0x0200
        if ($panelCoveredMenu) { $flags = $flags -bor 0x0040 }
        [void][SioKeyboard]::SetWindowPos($windowHandle, [IntPtr]::Zero, 0, 0, 0, 0, $flags)
        if ($wasMaximized -and ![SioKeyboard]::IsZoomed($windowHandle) -and ![SioKeyboard]::IsIconic($windowHandle)) {
            [void][SioKeyboard]::ShowWindowAsync($windowHandle, 3)
        }
        [void][SioKeyboard]::SetForegroundWindow($windowHandle)
    }

    $resolveProcess = Get-Process -Name Resolve -ErrorAction SilentlyContinue |
        Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -match 'DaVinci Resolve' } |
        Select-Object -First 1
    if (-not $resolveProcess) {
        throw 'DaVinci Resolve main window was not found. Keep Resolve open and try Integrate again.'
    }

    $alreadyOpen = Wait-ForResolveElement 'AI Assistants Configured' $resolveProcess.Id 300
    if ($alreadyOpen) {
        Wait-ForResolveElementToClose 'AI Assistants Configured' $resolveProcess.Id
        Add-Content -LiteralPath $logPath -Value 'The AI Assistants Configured dialog was already visible; no menu keys were sent.' -Encoding UTF8
        exit 0
    }

    [void][SioKeyboard]::SetThreadDpiAwarenessContext([IntPtr](-4))
    $targetHwnd = [IntPtr]$resolveProcess.MainWindowHandle
    $sioHwnd = [SioKeyboard]::FindWindow([uint32]$resolveProcess.Id, 'SIO Video Assistant')
    if ($sioHwnd -ne [IntPtr]::Zero) {
        $wasMaximized = [SioKeyboard]::IsZoomed($sioHwnd)
        # Keep SIO alive, but put its floating window behind Resolve so it
        # cannot intercept keyboard input or cover the menu being automated.
        [void][SioKeyboard]::SetWindowPos($sioHwnd, [IntPtr]1, 0, 0, 0, 0, 0x0213)
        Add-Content -LiteralPath $logPath -Value 'Moved the open SIO panel behind Resolve without closing it.' -Encoding UTF8
    }
    # Preserve the current Resolve window size and menu position.
    $targetPid = [uint32]0
    $targetThread = [SioKeyboard]::GetWindowThreadProcessId($targetHwnd, [ref]$targetPid)
    $currentThread = [SioKeyboard]::GetCurrentThreadId()
    [void][SioKeyboard]::AttachThreadInput($currentThread, $targetThread, $true)
    [void][SioKeyboard]::BringWindowToTop($targetHwnd)
    [void][SioKeyboard]::SetForegroundWindow($targetHwnd)
    [void][SioKeyboard]::SetActiveWindow($targetHwnd)
    [void][SioKeyboard]::SetFocus($targetHwnd)
    [void][SioKeyboard]::AttachThreadInput($currentThread, $targetThread, $false)

    $resolveHasFocus = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 100
        if ([SioKeyboard]::GetForegroundWindow() -eq $targetHwnd) {
            $resolveHasFocus = $true
            break
        }
    }
    if (-not $resolveHasFocus) {
        throw 'Windows did not focus the Resolve main window. The SIO panel may still be in front. No menu keys were sent; try Integrate again.'
    }
    Add-Content -LiteralPath $logPath -Value 'Resolve received foreground focus.' -Encoding UTF8
    # An owned Qt window can stay above its owner even after lowering it.
    # Only uncover the menu when SIO itself is still in the way.
    if ($sioHwnd -ne [IntPtr]::Zero) {
        $bounds = [SioKeyboard+RECT]::new()
        [void][SioKeyboard]::GetWindowRect($targetHwnd, [ref]$bounds)
        $monitor = [Windows.Forms.Screen]::FromHandle($targetHwnd).Bounds
        $originX = [Math]::Max($bounds.Left, $monitor.Left)
        $originY = [Math]::Max($bounds.Top, $monitor.Top)
        $dpiScale = [SioKeyboard]::GetDpiForWindow($targetHwnd) / 120.0
        foreach ($sampleX in 100,200,300,400) {
            if ([SioKeyboard]::RootAt(($originX + $sampleX*$dpiScale), ($originY + 15*$dpiScale)) -eq $sioHwnd) {
                $panelCoveredMenu = $true
                [void][SioKeyboard]::SetWindowPos($sioHwnd, [IntPtr]::Zero, 0, 0, 0, 0, 0x0097)
                Add-Content -LiteralPath $logPath -Value 'Uncovered the menu without changing SIO placement.' -Encoding UTF8
                break
            }
        }
    }

    function Select-ResolveLabel([string]$label) {
        $rect = [SioKeyboard+RECT]::new()
        [void][SioKeyboard]::GetWindowRect($targetHwnd, [ref]$rect)
        $screen = [Windows.Forms.Screen]::FromHandle($targetHwnd).Bounds
        $left = [Math]::Max($rect.Left, $screen.Left)
        $top = [Math]::Max($rect.Top, $screen.Top)
        $scale = [SioKeyboard]::GetDpiForWindow($targetHwnd) / 120.0
        $width = [Math]::Min([int](850*$scale), $rect.Right-$left)
        $height = [Math]::Min([int](940*$scale), $rect.Bottom-$top)
        if ($label -eq 'file') { $height = [int](34*$scale) }
        $image = [Drawing.Bitmap]::new($width,$height)
        $graphics = [Drawing.Graphics]::FromImage($image)
        $file = Join-Path $env:TEMP ("sio-menu-" + [guid]::NewGuid() + ".png")
        try {
            $graphics.CopyFromScreen($left,$top,0,0,$image.Size)
            $image.Save($file,[Drawing.Imaging.ImageFormat]::Png)
            Add-Content -LiteralPath $logPath -Value "Reading $label region $left,$top $width x $height" -Encoding UTF8
            $node = Join-Path $PackageRoot 'runtime\node.exe'
            if (!(Test-Path -LiteralPath $node -PathType Leaf)) {
                $node = (Get-Command node.exe -ErrorAction Stop).Source
            }
            $menuScript = Join-Path $PackageRoot 'src\resolve-menu.js'
            $stdoutLines = [Collections.Generic.List[string]]::new()
            $stderrLines = [Collections.Generic.List[string]]::new()
            $previousErrorAction = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
                & $node $menuScript $file $label 2>&1 | ForEach-Object {
                    if ($_ -is [System.Management.Automation.ErrorRecord]) {
                        $stderrLines.Add($_.ToString())
                    } elseif ($null -ne $_) {
                        $stdoutLines.Add($_.ToString())
                    }
                }
                $nodeExit = $LASTEXITCODE
            } finally {
                $ErrorActionPreference = $previousErrorAction
            }
            if ($stderrLines.Count -gt 0) {
                Add-Content -LiteralPath $logPath -Value $stderrLines -Encoding UTF8
            }
            if ($nodeExit -ne 0) {
                throw "Menu label reader exited with code $nodeExit while looking for '$label'."
            }
            $boxText = ($stdoutLines -join "`n").Trim()
            $box = if ($boxText) { $boxText | ConvertFrom-Json } else { $null }
            if (!$box) { throw "Could not identify the Resolve $label menu label." }
            Add-Content -LiteralPath $logPath -Value "Located $label at $box" -Encoding UTF8
            $x = [int](($box.x0+$box.x1)/2)
            $y = [int](($box.y0+$box.y1)/2)
            if ((Get-WindowProcessId ([SioKeyboard]::GetForegroundWindow())) -ne $resolveProcess.Id) {
                throw "Resolve lost focus during setup."
            }
            $before = $image.GetPixel($x,$y)
            $graphics.CopyFromScreen($left,$top,0,0,$image.Size)
            if ($image.GetPixel($x,$y).ToArgb() -ne $before.ToArgb()) { throw "Resolve moved during setup." }
            $hit = [SioKeyboard]::RootAt(($left+$x),($top+$y))
            if ($hit -eq $sioHwnd -or (Get-WindowProcessId $hit) -ne $resolveProcess.Id -or
                ($label -eq 'file' -and $hit -ne $targetHwnd)) {
                throw 'Another window covers the Resolve menu. No click was sent.'
            }
            if (![SioKeyboard]::SetCursorPos(($left+$x),($top+$y))) { throw 'Pointer unavailable.' }
            [SioKeyboard]::mouse_event(2,0,0,0,[UIntPtr]::Zero)
            [SioKeyboard]::mouse_event(4,0,0,0,[UIntPtr]::Zero)
        } finally {
            $graphics.Dispose()
            $image.Dispose()
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
        }
    }
    Start-Sleep -Milliseconds 450
    try {
        Select-ResolveLabel 'file'
    } catch {
        if ($_.Exception.Message -notlike 'Could not identify*') { throw }
        Start-Sleep -Milliseconds 600
        Select-ResolveLabel 'file'
    }
    Start-Sleep -Milliseconds 320
    Select-ResolveLabel 'setup'

    # Do not call this a success merely because the helper ran. Confirm the
    # specific Resolve dialog the user asked for is visible in Resolve's UI.
    $dialog = Wait-ForResolveElement 'AI Assistants Configured' $resolveProcess.Id 4000
    if (!$dialog -and ![SioKeyboard]::IsWindowEnabled($targetHwnd)) {
        Add-Content -LiteralPath $logPath -Value 'Resolve opened a modal dialog after Setup AI Assistants.' -Encoding UTF8
        # A modal Qt window can be visible without an accessible title.
        while (![SioKeyboard]::IsWindowEnabled($targetHwnd) -and !$resolveProcess.HasExited) {
            Start-Sleep -Milliseconds 300
        }
        exit 2
    }
    if (-not $dialog) {
        throw "Resolve did not show the 'AI Assistants Configured' dialog. The setup helper log is at $logPath. The SIO panel has been left open."
    }

    Add-Content -LiteralPath $logPath -Value 'Confirmed the visible AI Assistants Configured dialog in Resolve.' -Encoding UTF8
    # Keep the panel open behind Resolve while the user reviews its native
    # dialog; bring that same panel back automatically after they close it.
    Wait-ForResolveElementToClose 'AI Assistants Configured' $resolveProcess.Id
    exit 0
}
catch {
    Add-Content -LiteralPath $logPath -Value ('FAILED: ' + $_.Exception.Message) -Encoding UTF8
    exit 1
}
finally {
    if ($sioHwnd -ne [IntPtr]::Zero) {
        Restore-SioPanel $sioHwnd
        Add-Content -LiteralPath $logPath -Value "Returned to SIO. Originally maximized: $wasMaximized" -Encoding UTF8
    }
}
