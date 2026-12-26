param([long]$PanelHandle, [int]$OwnerPid, [string]$VideoPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class SioPanel {
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int left,top,right,bottom; }
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out Rect r);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h,int x,int y,int w,int height,bool repaint);
  public static bool Valid(IntPtr h, int id) { uint pid; return GetWindowThreadProcessId(h,out pid)!=0 && pid==id; }
}
"@
$parent = [IntPtr]$PanelHandle
if (![SioPanel]::Valid($parent,$OwnerPid)) { throw 'The SIO panel closed.' }
$rect = New-Object SioPanel+Rect
[void][SioPanel]::GetClientRect($parent,[ref]$rect)
$params = [System.Windows.Interop.HwndSourceParameters]::new('SIO playback',$rect.right,$rect.bottom)
$params.ParentWindow = $parent
$params.WindowStyle = 0x50000000
$params.SetPosition(0,0)
$hostWindow = [System.Windows.Interop.HwndSource]::new($params)
[xml]$layout = @"
<Grid xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Background="#191B20">
  <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
  <DockPanel Margin="14,10">
    <Button Name="Back" DockPanel.Dock="Right" Padding="14,5">Back to SIO</Button>
    <TextBlock Name="Title" Foreground="White" VerticalAlignment="Center" Text="Edited timeline   /   Preview" TextTrimming="CharacterEllipsis"/>
  </DockPanel>
  <MediaElement Grid.Row="1" Name="Player" LoadedBehavior="Manual" UnloadedBehavior="Close" Stretch="Uniform" Volume="0.7"/>
  <DockPanel Grid.Row="2" Margin="14">
    <Button Name="Toggle" Width="76" Padding="4,6">Pause</Button>
    <TextBlock Name="Clock" DockPanel.Dock="Right" Foreground="White" VerticalAlignment="Center"/>
    <Slider Name="Seek" Margin="12,0" VerticalAlignment="Center" Minimum="0" Maximum="1" IsMoveToPointEnabled="True"/>
  </DockPanel>
</Grid>
"@
$root = [Windows.Markup.XamlReader]::Load([System.Xml.XmlNodeReader]::new($layout))
$hostWindow.RootVisual = $root
$player = $root.FindName('Player')
$toggle = $root.FindName('Toggle')
$seek = $root.FindName('Seek')
$clock = $root.FindName('Clock')
$dispatcher = $root.Dispatcher
$timer = [Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromMilliseconds(140)
$root.FindName('Back').Add_Click({ $dispatcher.InvokeShutdown() })
$toggle.Add_Click({
    if ($toggle.Content -eq 'Pause') { $player.Pause(); $toggle.Content = 'Play' }
    else { $player.Play(); $toggle.Content = 'Pause' }
})
$player.Add_MediaEnded({ $player.Stop(); $toggle.Content = 'Play' })
$player.Add_MediaFailed({ $root.FindName('Title').Text = 'Playback failed. Check Windows MP4 support.'; $toggle.IsEnabled = $false })
$seek.Add_ValueChanged({ if (!$script:updating) { $player.Position = [TimeSpan]::FromSeconds($seek.Value) } })
$timer.Add_Tick({
    if (![SioPanel]::Valid($parent,$OwnerPid) -or $hostWindow.IsDisposed) { $dispatcher.InvokeShutdown(); return }
    $size = New-Object SioPanel+Rect
    [void][SioPanel]::GetClientRect($parent,[ref]$size)
    if ($size.right -gt 0 -and $size.bottom -gt 0 -and ($size.right -ne $script:rect.right -or $size.bottom -ne $script:rect.bottom)) {
        [void][SioPanel]::MoveWindow($hostWindow.Handle,0,0,$size.right,$size.bottom,$true)
        $script:rect = $size
    }
    if ($player.NaturalDuration.HasTimeSpan -and !$seek.IsMouseCaptureWithin) {
        $script:updating = $true
        $seek.Maximum = $player.NaturalDuration.TimeSpan.TotalSeconds
        $seek.Value = $player.Position.TotalSeconds
        $clock.Text = $player.Position.ToString('hh\:mm\:ss') + ' / ' + $player.NaturalDuration.TimeSpan.ToString('hh\:mm\:ss')
        $script:updating = $false
    }
})
try {
    $timer.Start()
    $uri = [UriBuilder]::new()
    $uri.Scheme = 'file'
    $uri.Host = ''
    $uri.Port = -1
    $uri.Path = $VideoPath.Replace('%','%25').Replace('#','%23')
    $player.Source = $uri.Uri
    $player.Play()
    [Windows.Threading.Dispatcher]::Run()
} finally {
    $timer.Stop()
    $player.Close()
    $hostWindow.Dispose()
}
