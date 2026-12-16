[CmdletBinding()]
param(
    [switch]$Silent,
    [switch]$ShortcutsOnly,
    [string]$VaultDir = "",
    [switch]$ScreenshotOnly,
    [string]$ScreenshotOut = "",
    [string]$PreviewPage = "configure"
)

$ErrorActionPreference = "Stop"

$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$IconPath = Join-Path $AppRoot "assets\booksos.ico"
$LogoPngPath = Join-Path $AppRoot "assets\booksos-icon-192.png"
if (-not (Test-Path $LogoPngPath)) {
    $LogoPngPath = Join-Path $AppRoot "dist\assets\booksos-icon-192.png"
}
if (-not (Test-Path $IconPath)) {
    $distIco = Join-Path $AppRoot "dist\assets\booksos.ico"
    if (Test-Path $distIco) { $IconPath = $distIco }
}

function Get-DefaultVaultPath {
    $sysDrive = ($env:SystemDrive.TrimEnd('\') + '\').ToUpperInvariant()
    try {
        $nonSys = [System.IO.DriveInfo]::GetDrives() |
            Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.Name.ToUpperInvariant() -ne $sysDrive } |
            Select-Object -First 1 -ExpandProperty Name
        if ($nonSys) {
            return (Join-Path ($nonSys.TrimEnd('\') + '\') "AlgoriseBooksOS")
        }
    } catch {}
    return (Join-Path $env:LOCALAPPDATA "AlgoriseBooksOS")
}

function Test-IsProtectedNonC([string]$PathValue) {
    if (-not $PathValue) { return $false }
    $sysRoot = ($env:SystemDrive.TrimEnd('\')).ToUpperInvariant()
    try {
        $root = [System.IO.Path]::GetPathRoot($PathValue).TrimEnd('\').ToUpperInvariant()
        return ($root -and $root -ne $sysRoot)
    } catch {
        return $false
    }
}

function Find-SystemPython {
    foreach ($cmd in @("py", "python", "python3")) {
        try {
            $found = Get-Command $cmd -ErrorAction SilentlyContinue
            if ($found) {
                if ($cmd -eq "py") {
                    & py -3 -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
                    if ($LASTEXITCODE -eq 0) { return @{ Exe = "py"; Args = "-3" } }
                } else {
                    & $found.Source -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
                    if ($LASTEXITCODE -eq 0) { return @{ Exe = $found.Source; Args = "" } }
                }
            }
        } catch {}
    }
    return $null
}

function Create-BooksShortcuts {
    param(
        [string]$RootDir,
        [string]$VaultDir,
        [string]$IcoFile,
        [bool]$MakeDesktop,
        [bool]$MakeStartMenu
    )
    $ws = New-Object -ComObject WScript.Shell
    $vbsPath = Join-Path $RootDir "Launch_BooksOS.vbs"
    $batPath = Join-Path $RootDir "Launch_BooksOS.bat"
    $wscriptExe = Join-Path $env:SystemRoot "System32\wscript.exe"
    $dataDir = Join-Path $VaultDir "data\accounting"

    $targets = @()
    if ($MakeDesktop) {
        $targets += (Join-Path ([Environment]::GetFolderPath("Desktop")) "Algorise BooksOS.lnk")
    }
    if ($MakeStartMenu) {
        $startDir = Join-Path ([Environment]::GetFolderPath("Programs")) "Algorise BooksOS"
        New-Item -ItemType Directory -Force -Path $startDir | Out-Null
        $targets += (Join-Path $startDir "Algorise BooksOS.lnk")
        $targets += (Join-Path ([Environment]::GetFolderPath("Programs")) "Algorise BooksOS.lnk")
    }

    foreach ($lnkPath in $targets) {
        $lnk = $ws.CreateShortcut($lnkPath)
        if ((Test-Path $vbsPath) -and (Test-Path $wscriptExe)) {
            $lnk.TargetPath = $wscriptExe
            $lnk.Arguments = "//nologo `"$vbsPath`" --data-dir `"$dataDir`""
        } else {
            $lnk.TargetPath = $batPath
            $lnk.Arguments = "--data-dir `"$dataDir`""
        }
        $lnk.WorkingDirectory = $RootDir
        $lnk.Description = "Algorise BooksOS — Offline GST & Tally Accounting (Vault: $VaultDir)"
        if ($IcoFile -and (Test-Path $IcoFile)) {
            $lnk.IconLocation = "$IcoFile,0"
        }
        $lnk.Save()
    }

    # Notify Explorer shell so desktop icon updates immediately
    try {
        $sig = '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);'
        $shellNotify = Add-Type -MemberDefinition $sig -Name "ShellRefreshHelper" -Namespace "BooksOS" -PassThru
        $shellNotify::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
    } catch {}
}

$DefaultVault = Get-DefaultVaultPath
$EffectiveVault = if ($VaultDir) { $VaultDir } else { $DefaultVault }

if ($ShortcutsOnly) {
    Create-BooksShortcuts -RootDir $AppRoot -VaultDir $EffectiveVault -IcoFile $IconPath -MakeDesktop $true -MakeStartMenu $true
    exit 0
}

if ($Silent) {
    # Headless fallback for scripted CI / /AUTO calls
    New-Item -ItemType Directory -Force -Path (Join-Path $EffectiveVault "data\accounting") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $EffectiveVault "rolling_backups") | Out-Null
    $localAppDir = Join-Path $env:LOCALAPPDATA "AlgoriseBooksOS"
    New-Item -ItemType Directory -Force -Path $localAppDir | Out-Null
    [System.IO.File]::WriteAllText((Join-Path $localAppDir "storage_root.txt"), $EffectiveVault, [System.Text.Encoding]::UTF8)
    Create-BooksShortcuts -RootDir $AppRoot -VaultDir $EffectiveVault -IcoFile $IconPath -MakeDesktop $true -MakeStartMenu $true
    exit 0
}

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase, System.Windows.Forms, System.Drawing

[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Algorise BooksOS — Offline Desktop Setup"
        Width="820" Height="550"
        WindowStartupLocation="CenterScreen"
        ResizeMode="CanMinimize"
        Background="#F8FAFC"
        FontFamily="Segoe UI">
    <Window.Resources>
        <Style TargetType="Button" x:Key="PrimaryBtn">
            <Setter Property="Background" Value="#2563EB"/>
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="FontSize" Value="13.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="20,10"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="bg" Background="{TemplateBinding Background}" CornerRadius="8" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="bg" Property="Background" Value="#1D4ED8"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="bg" Property="Background" Value="#94A3B8"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style TargetType="Button" x:Key="SecondaryBtn">
            <Setter Property="Background" Value="#FFFFFF"/>
            <Setter Property="Foreground" Value="#1E293B"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="14,8"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="BorderBrush" Value="#CBD5E1"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="bg" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="7" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="bg" Property="Background" Value="#F1F5F9"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
    </Window.Resources>

    <Grid>
        <Grid.ColumnDefinitions>
            <ColumnDefinition Width="252"/>
            <ColumnDefinition Width="*"/>
        </Grid.ColumnDefinitions>

        <!-- LEFT BRAND SIDEBAR -->
        <Border Grid.Column="0" Padding="24,26">
            <Border.Background>
                <LinearGradientBrush StartPoint="0,0" EndPoint="0.4,1">
                    <GradientStop Color="#0B1324" Offset="0"/>
                    <GradientStop Color="#122B56" Offset="0.68"/>
                    <GradientStop Color="#164E63" Offset="1"/>
                </LinearGradientBrush>
            </Border.Background>
            <DockPanel LastChildFill="True">
                <StackPanel DockPanel.Dock="Bottom" Margin="0,12,0,0">
                    <Border Background="#1E293B" CornerRadius="7" Padding="10,8" BorderBrush="#334155" BorderThickness="1">
                        <StackPanel>
                            <TextBlock Text="7-Day Full Free Trial" Foreground="#34D399" FontSize="11.5" FontWeight="Bold"/>
                            <TextBlock Text="No card required · Protected Non-C: Vault" Foreground="#94A3B8" FontSize="10" TextWrapping="Wrap" Margin="0,3,0,0"/>
                        </StackPanel>
                    </Border>
                </StackPanel>

                <StackPanel>
                    <StackPanel Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,0,22">
                        <Border Width="52" Height="52" CornerRadius="12" Background="#0F172A" Padding="2" Margin="0,0,12,0">
                            <Image x:Name="SidebarLogoImg" Width="48" Height="48" Stretch="Uniform"/>
                        </Border>
                        <StackPanel VerticalAlignment="Center">
                            <TextBlock Text="Algorise BooksOS" Foreground="#FFFFFF" FontSize="16" FontWeight="Bold"/>
                            <TextBlock Text="Offline Desktop Edition" Foreground="#7DD3FC" FontSize="11.5" Margin="0,2,0,0"/>
                        </StackPanel>
                    </StackPanel>

                    <TextBlock Text="SETUP PROGRESS" Foreground="#64748B" FontSize="10" FontWeight="Bold" Margin="0,4,0,10"/>

                    <StackPanel x:Name="SideStep1" Orientation="Horizontal" Margin="0,6">
                        <TextBlock x:Name="SideDot1" Text="●" Foreground="#38BDF8" FontSize="13" Width="20"/>
                        <TextBlock x:Name="SideLbl1" Text="Storage &amp; Shortcuts" Foreground="#FFFFFF" FontSize="12.5" FontWeight="SemiBold"/>
                    </StackPanel>
                    <StackPanel x:Name="SideStep2" Orientation="Horizontal" Margin="0,6">
                        <TextBlock x:Name="SideDot2" Text="○" Foreground="#64748B" FontSize="13" Width="20"/>
                        <TextBlock x:Name="SideLbl2" Text="Python Engine Check" Foreground="#94A3B8" FontSize="12.5"/>
                    </StackPanel>
                    <StackPanel x:Name="SideStep3" Orientation="Horizontal" Margin="0,6">
                        <TextBlock x:Name="SideDot3" Text="○" Foreground="#64748B" FontSize="13" Width="20"/>
                        <TextBlock x:Name="SideLbl3" Text="Offline Packages &amp; Vault" Foreground="#94A3B8" FontSize="12.5"/>
                    </StackPanel>
                    <StackPanel x:Name="SideStep4" Orientation="Horizontal" Margin="0,6">
                        <TextBlock x:Name="SideDot4" Text="○" Foreground="#64748B" FontSize="13" Width="20"/>
                        <TextBlock x:Name="SideLbl4" Text="Ready to Launch" Foreground="#94A3B8" FontSize="12.5"/>
                    </StackPanel>

                    <Border Height="1" Background="#1E3A5F" Margin="0,20,0,16"/>
                    <TextBlock Text="✓  100% Offline SQLite WAL" Foreground="#CBD5E1" FontSize="11.5" Margin="0,3"/>
                    <TextBlock Text="✓  Auto Cloud Mirror Sync" Foreground="#CBD5E1" FontSize="11.5" Margin="0,3"/>
                    <TextBlock Text="✓  TallyPrime Pro Shortcut UX" Foreground="#CBD5E1" FontSize="11.5" Margin="0,3"/>
                    <TextBlock Text="✓  A4 GST PDF &amp; 80mm POS Slip" Foreground="#CBD5E1" FontSize="11.5" Margin="0,3"/>
                </StackPanel>
            </DockPanel>
        </Border>

        <!-- RIGHT WIZARD STAGE -->
        <Grid Grid.Column="1" Background="#F8FAFC" Margin="26,24,26,22">
            <!-- PAGE 1: CONFIGURE & INSTALL -->
            <DockPanel x:Name="PageConfigure" Visibility="Visible" LastChildFill="True">
                <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,14,0,0">
                    <Button x:Name="BtnCancel1" Content="Cancel" Style="{StaticResource SecondaryBtn}" Margin="0,0,10,0"/>
                    <Button x:Name="BtnInstallNow" Content="Install Algorise BooksOS  →" Style="{StaticResource PrimaryBtn}"/>
                </StackPanel>

                <StackPanel>
                    <TextBlock Text="Welcome to Algorise BooksOS Setup" Foreground="#0F172A" FontSize="20" FontWeight="Bold"/>
                    <TextBlock Text="Install your zero-loss offline accounting workspace in one click." Foreground="#475569" FontSize="12.5" Margin="0,4,0,18"/>

                    <!-- VAULT LOCATION CARD -->
                    <Border Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="16" Margin="0,0,0,14">
                        <StackPanel>
                            <DockPanel Margin="0,0,0,8">
                                <Border x:Name="DriveGuardPill" DockPanel.Dock="Right" Background="#DCFCE7" CornerRadius="10" Padding="8,3">
                                    <TextBlock x:Name="DriveGuardText" Text="Non-C: OS-Wipe Protected" Foreground="#166534" FontSize="10.5" FontWeight="Bold"/>
                                </Border>
                                <TextBlock Text="Protected Data &amp; Backup Vault" Foreground="#0F172A" FontSize="13.5" FontWeight="Bold" VerticalAlignment="Center"/>
                            </DockPanel>
                            <TextBlock Text="Ledgers, GST bills, SQLite WAL database, and rolling backups are stored here outside Windows C: drive whenever available." Foreground="#64748B" FontSize="11.5" TextWrapping="Wrap" Margin="0,0,0,10"/>
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="Auto"/>
                                </Grid.ColumnDefinitions>
                                <TextBox x:Name="TxtVaultPath" Grid.Column="0" FontFamily="Consolas" FontSize="12" Padding="8,7" Background="#F8FAFC" BorderBrush="#CBD5E1" Foreground="#0F172A" Margin="0,0,8,0"/>
                                <Button x:Name="BtnBrowseVault" Grid.Column="1" Content="Change Folder..." Style="{StaticResource SecondaryBtn}"/>
                            </Grid>
                        </StackPanel>
                    </Border>

                    <!-- OPTIONS CARD -->
                    <Border Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="16">
                        <StackPanel>
                            <TextBlock Text="Desktop &amp; Launch Preferences" Foreground="#0F172A" FontSize="13.5" FontWeight="Bold" Margin="0,0,0,10"/>
                            <CheckBox x:Name="ChkDesktopShortcut" IsChecked="True" Content="Create Desktop shortcut with Algorise BooksOS logo" Foreground="#1E293B" FontSize="12.5" Margin="0,4"/>
                            <CheckBox x:Name="ChkStartMenu" IsChecked="True" Content="Add Algorise BooksOS to Windows Start Menu" Foreground="#1E293B" FontSize="12.5" Margin="0,6"/>
                            <CheckBox x:Name="ChkAutoLaunch" IsChecked="True" Content="Open Algorise BooksOS Desktop App automatically after setup" Foreground="#1E293B" FontSize="12.5" Margin="0,6,0,2"/>
                        </StackPanel>
                    </Border>
                </StackPanel>
            </DockPanel>

            <!-- PAGE 2: PROGRESS -->
            <DockPanel x:Name="PageProgress" Visibility="Collapsed" LastChildFill="True">
                <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,12,0,0">
                    <Button x:Name="BtnToggleLog" Content="Show Technical Log" Style="{StaticResource SecondaryBtn}" Margin="0,0,8,0"/>
                    <Button x:Name="BtnInstallRetry" Content="Retry Setup" Style="{StaticResource PrimaryBtn}" Visibility="Collapsed"/>
                </StackPanel>

                <StackPanel>
                    <TextBlock x:Name="LblInstallTitle" Text="Setting Up Algorise BooksOS..." Foreground="#0F172A" FontSize="20" FontWeight="Bold"/>
                    <TextBlock x:Name="LblInstallSubtitle" Text="Please wait a moment while your offline desktop engine is prepared." Foreground="#475569" FontSize="12.5" Margin="0,4,0,16"/>

                    <Border Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="18" Margin="0,0,0,12">
                        <StackPanel>
                            <DockPanel Margin="0,0,0,8">
                                <TextBlock x:Name="LblPercent" DockPanel.Dock="Right" Text="10%" Foreground="#2563EB" FontSize="13" FontWeight="Bold"/>
                                <TextBlock x:Name="LblTaskStage" Text="Checking local Python environment..." Foreground="#0F172A" FontSize="13" FontWeight="SemiBold"/>
                            </DockPanel>
                            <ProgressBar x:Name="InstallProgressBar" Minimum="0" Maximum="100" Value="10" Height="12" Foreground="#2563EB" Background="#E2E8F0" BorderThickness="0"/>

                            <StackPanel Margin="0,14,0,0">
                                <TextBlock x:Name="TaskRow1" Text="●  Verifying isolated local runtime..." Foreground="#0F172A" FontSize="12" Margin="0,3"/>
                                <TextBlock x:Name="TaskRow2" Text="○  Preparing offline desktop engine dependencies" Foreground="#64748B" FontSize="12" Margin="0,3"/>
                                <TextBlock x:Name="TaskRow3" Text="○  Configuring protected storage vault" Foreground="#64748B" FontSize="12" Margin="0,3"/>
                                <TextBlock x:Name="TaskRow4" Text="○  Creating Desktop &amp; Start Menu icon shortcuts" Foreground="#64748B" FontSize="12" Margin="0,3"/>
                            </StackPanel>
                        </StackPanel>
                    </Border>

                    <!-- EXPANDABLE LOG -->
                    <TextBox x:Name="TxtInstallLog" Visibility="Collapsed" Height="140" IsReadOnly="True" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Auto"
                             FontFamily="Consolas" FontSize="11" Background="#0F172A" Foreground="#E2E8F0" Padding="10" BorderThickness="0" TextWrapping="Wrap"/>

                    <!-- ERROR BANNER -->
                    <Border x:Name="ErrorBanner" Visibility="Collapsed" Background="#FEF2F2" BorderBrush="#FECACA" BorderThickness="1" CornerRadius="8" Padding="12" Margin="0,8,0,0">
                        <StackPanel>
                            <TextBlock x:Name="LblErrorMessage" Text="Setup encountered an issue." Foreground="#991B1B" FontSize="12" FontWeight="SemiBold" TextWrapping="Wrap"/>
                            <Button x:Name="BtnInstallPythonWinget" Content="Install Python 3.11 Automatically" Style="{StaticResource SecondaryBtn}" Visibility="Collapsed" HorizontalAlignment="Left" Margin="0,8,0,0"/>
                        </StackPanel>
                    </Border>
                </StackPanel>
            </DockPanel>

            <!-- PAGE 3: COMPLETE -->
            <DockPanel x:Name="PageDone" Visibility="Collapsed" LastChildFill="True">
                <StackPanel DockPanel.Dock="Bottom" Orientation="Horizontal" HorizontalAlignment="Right" Margin="0,14,0,0">
                    <Button x:Name="BtnFinishClose" Content="Close" Style="{StaticResource SecondaryBtn}" Margin="0,0,10,0"/>
                    <Button x:Name="BtnLaunchNow" Content="Launch Algorise BooksOS  →" Style="{StaticResource PrimaryBtn}"/>
                </StackPanel>

                <StackPanel>
                    <Border Width="52" Height="52" CornerRadius="26" Background="#DCFCE7" HorizontalAlignment="Left" Margin="0,0,0,14">
                        <TextBlock Text="✓" Foreground="#16A34A" FontSize="26" FontWeight="Bold" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                    </Border>
                    <TextBlock Text="Algorise BooksOS Is Ready!" Foreground="#0F172A" FontSize="22" FontWeight="Bold"/>
                    <TextBlock Text="Your offline GST billing &amp; Tally-grade accounting workspace is installed and protected." Foreground="#475569" FontSize="13" TextWrapping="Wrap" Margin="0,4,0,18"/>

                    <Border Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1" CornerRadius="10" Padding="18">
                        <StackPanel>
                            <TextBlock Text="INSTALLATION SUMMARY" Foreground="#64748B" FontSize="10.5" FontWeight="Bold" Margin="0,0,0,10"/>
                            <TextBlock x:Name="SummaryAppRow" Text="Application Folder : ..." Foreground="#0F172A" FontSize="11.5" FontFamily="Consolas" TextWrapping="Wrap" Margin="0,4"/>
                            <TextBlock x:Name="SummaryVaultRow" Text="Data Vault Folder  : ..." Foreground="#166534" FontSize="11.5" FontWeight="Bold" FontFamily="Consolas" TextWrapping="Wrap" Margin="0,4"/>
                            <TextBlock x:Name="SummaryBackupRow" Text="Rolling Backups    : ..." Foreground="#0F172A" FontSize="11.5" FontFamily="Consolas" TextWrapping="Wrap" Margin="0,4"/>
                            <TextBlock x:Name="SummaryShortcutRow" Text="Desktop Shortcut   : Algorise BooksOS (Branded Logo Ready)" Foreground="#1D4ED8" FontSize="12" FontWeight="SemiBold" TextWrapping="Wrap" Margin="0,6,0,0"/>
                        </StackPanel>
                    </Border>
                </StackPanel>
            </DockPanel>
        </Grid>
    </Grid>
</Window>
'@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$Window = [Windows.Markup.XamlReader]::Load($reader)

if (Test-Path $IconPath) {
    try {
        $bmpIcon = New-Object System.Windows.Media.Imaging.BitmapImage
        $bmpIcon.BeginInit()
        $bmpIcon.UriSource = New-Object System.Uri($IconPath)
        $bmpIcon.CacheOption = [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad
        $bmpIcon.EndInit()
        $Window.Icon = $bmpIcon
    } catch {}
}

$SidebarLogoImg = $Window.FindName("SidebarLogoImg")
if (Test-Path $LogoPngPath) {
    try {
        $bmpLogo = New-Object System.Windows.Media.Imaging.BitmapImage
        $bmpLogo.BeginInit()
        $bmpLogo.UriSource = New-Object System.Uri($LogoPngPath)
        $bmpLogo.CacheOption = [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad
        $bmpLogo.EndInit()
        $SidebarLogoImg.Source = $bmpLogo
    } catch {}
}

$PageConfigure = $Window.FindName("PageConfigure")
$PageProgress  = $Window.FindName("PageProgress")
$PageDone      = $Window.FindName("PageDone")

$TxtVaultPath  = $Window.FindName("TxtVaultPath")
$DriveGuardPill = $Window.FindName("DriveGuardPill")
$DriveGuardText = $Window.FindName("DriveGuardText")
$BtnBrowseVault = $Window.FindName("BtnBrowseVault")
$ChkDesktopShortcut = $Window.FindName("ChkDesktopShortcut")
$ChkStartMenu       = $Window.FindName("ChkStartMenu")
$ChkAutoLaunch      = $Window.FindName("ChkAutoLaunch")
$BtnCancel1         = $Window.FindName("BtnCancel1")
$BtnInstallNow      = $Window.FindName("BtnInstallNow")

$LblInstallTitle    = $Window.FindName("LblInstallTitle")
$LblInstallSubtitle = $Window.FindName("LblInstallSubtitle")
$LblPercent         = $Window.FindName("LblPercent")
$LblTaskStage       = $Window.FindName("LblTaskStage")
$InstallProgressBar = $Window.FindName("InstallProgressBar")
$TaskRow1           = $Window.FindName("TaskRow1")
$TaskRow2           = $Window.FindName("TaskRow2")
$TaskRow3           = $Window.FindName("TaskRow3")
$TaskRow4           = $Window.FindName("TaskRow4")
$BtnToggleLog       = $Window.FindName("BtnToggleLog")
$TxtInstallLog      = $Window.FindName("TxtInstallLog")
$ErrorBanner        = $Window.FindName("ErrorBanner")
$LblErrorMessage    = $Window.FindName("LblErrorMessage")
$BtnInstallPythonWinget = $Window.FindName("BtnInstallPythonWinget")
$BtnInstallRetry    = $Window.FindName("BtnInstallRetry")

$BtnFinishClose     = $Window.FindName("BtnFinishClose")
$BtnLaunchNow       = $Window.FindName("BtnLaunchNow")
$SummaryAppRow      = $Window.FindName("SummaryAppRow")
$SummaryVaultRow    = $Window.FindName("SummaryVaultRow")
$SummaryBackupRow   = $Window.FindName("SummaryBackupRow")
$SummaryShortcutRow = $Window.FindName("SummaryShortcutRow")

$SideDots = @($Window.FindName("SideDot1"), $Window.FindName("SideDot2"), $Window.FindName("SideDot3"), $Window.FindName("SideDot4"))
$SideLbls = @($Window.FindName("SideLbl1"), $Window.FindName("SideLbl2"), $Window.FindName("SideLbl3"), $Window.FindName("SideLbl4"))

function Set-SidebarStep([int]$ActiveIdx) {
    for ($i = 0; $i -lt 4; $i++) {
        $stepNum = $i + 1
        if ($stepNum -lt $ActiveIdx) {
            $SideDots[$i].Text = "✓"
            $SideDots[$i].Foreground = "#34D399"
            $SideLbls[$i].Foreground = "#E2E8F0"
            $SideLbls[$i].FontWeight = "Normal"
        } elseif ($stepNum -eq $ActiveIdx) {
            $SideDots[$i].Text = "●"
            $SideDots[$i].Foreground = "#38BDF8"
            $SideLbls[$i].Foreground = "#FFFFFF"
            $SideLbls[$i].FontWeight = "SemiBold"
        } else {
            $SideDots[$i].Text = "○"
            $SideDots[$i].Foreground = "#64748B"
            $SideLbls[$i].Foreground = "#94A3B8"
            $SideLbls[$i].FontWeight = "Normal"
        }
    }
}

function Update-DriveBadge([string]$PathStr) {
    if (Test-IsProtectedNonC $PathStr) {
        $DriveGuardPill.Background = "#DCFCE7"
        $DriveGuardText.Foreground = "#166534"
        $DriveGuardText.Text = "Non-C: OS-Wipe Protected"
    } else {
        $DriveGuardPill.Background = "#FEF3C7"
        $DriveGuardText.Foreground = "#92400E"
        $DriveGuardText.Text = "C: Drive (Enable Cloud Mirror)"
    }
}

$TxtVaultPath.Text = $DefaultVault
Update-DriveBadge $DefaultVault
$TxtVaultPath.Add_TextChanged({ Update-DriveBadge $TxtVaultPath.Text })

$BtnBrowseVault.Add_Click({
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = "Choose Protected Data Vault Folder for Algorise BooksOS (Recommended: D:\AlgoriseBooksOS)"
    $dlg.ShowNewFolderButton = $true
    if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $picked = $dlg.SelectedPath
        if ($picked -notmatch 'AlgoriseBooksOS$') {
            $picked = Join-Path $picked "AlgoriseBooksOS"
        }
        $TxtVaultPath.Text = $picked
    }
})

$BtnCancel1.Add_Click({ $Window.Close() })
$BtnFinishClose.Add_Click({ $Window.Close() })

$BtnToggleLog.Add_Click({
    if ($TxtInstallLog.Visibility -eq "Visible") {
        $TxtInstallLog.Visibility = "Collapsed"
        $BtnToggleLog.Content = "Show Technical Log"
    } else {
        $TxtInstallLog.Visibility = "Visible"
        $BtnToggleLog.Content = "Hide Technical Log"
    }
})

function Start-BooksApp {
    $vbs = Join-Path $AppRoot "Launch_BooksOS.vbs"
    $bat = Join-Path $AppRoot "Launch_BooksOS.bat"
    $vault = $TxtVaultPath.Text.Trim()
    $dataDir = Join-Path $vault "data\accounting"
    if (Test-Path $vbs) {
        Start-Process -FilePath (Join-Path $env:SystemRoot "System32\wscript.exe") -ArgumentList "//nologo `"$vbs`" --data-dir `"$dataDir`""
    } elseif (Test-Path $bat) {
        Start-Process -FilePath $bat -ArgumentList "--data-dir `"$dataDir`"" -WindowStyle Hidden
    }
}

$BtnLaunchNow.Add_Click({
    Start-BooksApp
    $Window.Close()
})

$sync = [hashtable]::Synchronized(@{
    Pct = 5
    Stage = "Initializing setup..."
    Log = [System.Text.StringBuilder]::new()
    RowStates = @("active", "pending", "pending", "pending")
    Done = $false
    Failed = $false
    MissingPython = $false
    ErrorText = ""
    SideStep = 2
})

$timer = New-Object System.Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(90)

function Apply-RowStyle($tb, [string]$state, [string]$baseText) {
    if ($state -eq "done") {
        $tb.Text = "✓  $baseText"
        $tb.Foreground = "#16A34A"
        $tb.FontWeight = "SemiBold"
    } elseif ($state -eq "active") {
        $tb.Text = "●  $baseText"
        $tb.Foreground = "#2563EB"
        $tb.FontWeight = "SemiBold"
    } elseif ($state -eq "error") {
        $tb.Text = "✕  $baseText"
        $tb.Foreground = "#DC2626"
        $tb.FontWeight = "SemiBold"
    } else {
        $tb.Text = "○  $baseText"
        $tb.Foreground = "#64748B"
        $tb.FontWeight = "Normal"
    }
}

$timer.Add_Tick({
    $InstallProgressBar.Value = $sync.Pct
    $LblPercent.Text = "$($sync.Pct)%"
    $LblTaskStage.Text = $sync.Stage
    Set-SidebarStep $sync.SideStep

    Apply-RowStyle $TaskRow1 $sync.RowStates[0] "Isolated local Python runtime"
    Apply-RowStyle $TaskRow2 $sync.RowStates[1] "Offline desktop engine packages"
    Apply-RowStyle $TaskRow3 $sync.RowStates[2] "Protected SQLite WAL vault & backups"
    Apply-RowStyle $TaskRow4 $sync.RowStates[3] "Desktop & Start Menu icon shortcuts"

    $logStr = $sync.Log.ToString()
    if ($TxtInstallLog.Text.Length -ne $logStr.Length) {
        $TxtInstallLog.Text = $logStr
        $TxtInstallLog.ScrollToEnd()
    }

    if ($sync.Failed) {
        $timer.Stop()
        $LblInstallTitle.Text = "Setup Needs Attention"
        $LblInstallSubtitle.Text = "Please review the message below to complete installation."
        $ErrorBanner.Visibility = "Visible"
        $LblErrorMessage.Text = $sync.ErrorText
        $BtnInstallRetry.Visibility = "Visible"
        if ($sync.MissingPython) { $BtnInstallPythonWinget.Visibility = "Visible" }
    } elseif ($sync.Done) {
        $timer.Stop()
        Set-SidebarStep 5
        $vault = $TxtVaultPath.Text.Trim()
        $SummaryAppRow.Text = "Application Folder : $AppRoot"
        $SummaryVaultRow.Text = "Data Vault Folder  : $vault\data\accounting"
        $SummaryBackupRow.Text = "Rolling Backups    : $vault\rolling_backups"
        $SummaryShortcutRow.Text = if ($ChkDesktopShortcut.IsChecked) { "Desktop Shortcut   : Algorise BooksOS (Branded Logo Ready)" } else { "Start Menu App     : Algorise BooksOS Ready" }
        $PageProgress.Visibility = "Collapsed"
        $PageDone.Visibility = "Visible"
        if ($ChkAutoLaunch.IsChecked) {
            Start-BooksApp
        }
    }
})

function Run-InstallPipeline {
    $ErrorBanner.Visibility = "Collapsed"
    $BtnInstallPythonWinget.Visibility = "Collapsed"
    $BtnInstallRetry.Visibility = "Collapsed"
    $LblInstallTitle.Text = "Setting Up Algorise BooksOS..."
    $LblInstallSubtitle.Text = "Please wait a moment while your offline desktop engine is prepared."

    $sync.Pct = 10
    $sync.Stage = "Checking Python 3.10+ runtime..."
    $sync.RowStates = @("active", "pending", "pending", "pending")
    $sync.Done = $false
    $sync.Failed = $false
    $sync.MissingPython = $false
    $sync.ErrorText = ""
    $sync.SideStep = 2
    [void]$sync.Log.Clear()

    $vaultTarget = $TxtVaultPath.Text.Trim()
    $doDesktop = [bool]$ChkDesktopShortcut.IsChecked
    $doStartMenu = [bool]$ChkStartMenu.IsChecked

    $PageConfigure.Visibility = "Collapsed"
    $PageDone.Visibility = "Collapsed"
    $PageProgress.Visibility = "Visible"
    $timer.Start()

    $rs = [runspacefactory]::CreateRunspace()
    $rs.Open()
    $ps = [powershell]::Create()
    $ps.Runspace = $rs
    [void]$ps.AddScript({
        param($AppRoot, $VaultTarget, $IconPath, $DoDesktop, $DoStartMenu, $sync)
        function AppendLog([string]$line) {
            if ($line) { [void]$sync.Log.AppendLine($line) }
        }
        try {
            AppendLog "AppRoot: $AppRoot"
            AppendLog "VaultTarget: $VaultTarget"
            $venvPy = Join-Path $AppRoot ".venv\Scripts\python.exe"
            if (-not (Test-Path $venvPy)) {
                $pyFound = $null
                foreach ($c in @("py", "python", "python3")) {
                    $cmdObj = Get-Command $c -ErrorAction SilentlyContinue
                    if ($cmdObj) {
                        if ($c -eq "py") {
                            & py -3 -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
                            if ($LASTEXITCODE -eq 0) { $pyFound = @("py", "-3"); break }
                        } else {
                            & $cmdObj.Source -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
                            if ($LASTEXITCODE -eq 0) { $pyFound = @($cmdObj.Source); break }
                        }
                    }
                }
                if (-not $pyFound) {
                    $sync.MissingPython = $true
                    $sync.RowStates[0] = "error"
                    $sync.ErrorText = "Python 3.10+ is required on this PC to initialize the local accounting engine. Click below to install Python 3.11 via Windows Winget."
                    $sync.Failed = $true
                    return
                }
                $sync.Pct = 22
                $sync.Stage = "Creating isolated .venv environment..."
                AppendLog "Creating venv via $($pyFound -join ' ')..."
                $venvTarget = Join-Path $AppRoot ".venv"
                if ($pyFound.Count -eq 2) {
                    $out = & $pyFound[0] $pyFound[1] -m venv $venvTarget 2>&1
                } else {
                    $out = & $pyFound[0] -m venv $venvTarget 2>&1
                }
                $out | ForEach-Object { AppendLog "$_" }
                if (-not (Test-Path $venvPy)) {
                    $sync.RowStates[0] = "error"
                    $sync.ErrorText = "Failed to create Python virtual environment inside $venvTarget."
                    $sync.Failed = $true
                    return
                }
            }
            $sync.RowStates[0] = "done"
            $sync.RowStates[1] = "active"
            $sync.SideStep = 3
            $sync.Pct = 42
            $sync.Stage = "Verifying offline backend packages..."

            & $venvPy -c "import importlib.util, fastapi, uvicorn, cryptography, httpx, pydantic_settings; assert importlib.util.find_spec('python_multipart') or importlib.util.find_spec('multipart')" 2>$null
            if ($LASTEXITCODE -ne 0) {
                $reqFile = Join-Path $AppRoot "requirements_desktop.txt"
                if (-not (Test-Path $reqFile)) { $reqFile = Join-Path $AppRoot "requirements.txt" }
                $wheelsDir = Join-Path $AppRoot "wheels"
                $pipExit = 1
                if (Test-Path $wheelsDir) {
                    $sync.Pct = 52
                    $sync.Stage = "Installing pre-packaged offline wheels (zero internet)..."
                    AppendLog "pip install --no-index --find-links $wheelsDir -r $reqFile"
                    $pipOut = & $venvPy -m pip install --no-index --find-links "$wheelsDir" --no-input -r "$reqFile" 2>&1
                    $pipExit = $LASTEXITCODE
                    $pipOut | ForEach-Object { AppendLog "$_" }
                }
                if ($pipExit -ne 0) {
                    $sync.Pct = 58
                    $sync.Stage = "Installing offline accounting packages (first run only)..."
                    AppendLog "pip install -r $reqFile"
                    $pipOut = & $venvPy -m pip install --prefer-binary --no-input -r $reqFile 2>&1
                    $pipExit = $LASTEXITCODE
                    $pipOut | ForEach-Object { AppendLog "$_" }
                }
                if ($pipExit -ne 0) {
                    $sync.RowStates[1] = "error"
                    $sync.ErrorText = "Package installation failed. Connect to internet once or copy offline wheels into '$wheelsDir', then click Retry."
                    $sync.Failed = $true
                    return
                }
            } else {
                AppendLog "Offline dependencies already verified in .venv."
            }
            $sync.RowStates[1] = "done"
            $sync.RowStates[2] = "active"
            $sync.Pct = 78
            $sync.Stage = "Configuring protected data vault & rolling backups..."

            $acctDir = Join-Path $VaultTarget "data\accounting"
            $bakDir = Join-Path $VaultTarget "rolling_backups"
            New-Item -ItemType Directory -Force -Path $acctDir | Out-Null
            New-Item -ItemType Directory -Force -Path $bakDir | Out-Null

            $localApp = Join-Path $env:LOCALAPPDATA "AlgoriseBooksOS"
            New-Item -ItemType Directory -Force -Path $localApp | Out-Null
            $targetDb = Join-Path $acctDir "books_os.db"

            $srcDbCandidates = @(
                (Join-Path $AppRoot "data\accounting\books_os.db"),
                (Join-Path $localApp "data\accounting\books_os.db")
            )
            foreach ($cand in $srcDbCandidates) {
                if ((Test-Path $cand) -and (-not (Test-Path $targetDb))) {
                    AppendLog "Migrating database cleanly to $targetDb..."
                    & $venvPy -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $cand $targetDb 2>&1 | ForEach-Object { AppendLog "$_" }
                    break
                }
            }
            [System.IO.File]::WriteAllText((Join-Path $localApp "storage_root.txt"), $VaultTarget, [System.Text.Encoding]::UTF8)

            $sync.RowStates[2] = "done"
            $sync.RowStates[3] = "active"
            $sync.SideStep = 4
            $sync.Pct = 92
            $sync.Stage = "Creating Desktop & Start Menu shortcuts with BooksOS icon..."

            $ws = New-Object -ComObject WScript.Shell
            $vbsPath = Join-Path $AppRoot "Launch_BooksOS.vbs"
            $batPath = Join-Path $AppRoot "Launch_BooksOS.bat"
            $wscriptExe = Join-Path $env:SystemRoot "System32\wscript.exe"
            $lnkList = @()
            if ($DoDesktop) { $lnkList += (Join-Path ([Environment]::GetFolderPath("Desktop")) "Algorise BooksOS.lnk") }
            if ($DoStartMenu) {
                $smSub = Join-Path ([Environment]::GetFolderPath("Programs")) "Algorise BooksOS"
                New-Item -ItemType Directory -Force -Path $smSub | Out-Null
                $lnkList += (Join-Path $smSub "Algorise BooksOS.lnk")
                $lnkList += (Join-Path ([Environment]::GetFolderPath("Programs")) "Algorise BooksOS.lnk")
                $vaultLnk = $ws.CreateShortcut((Join-Path $smSub "Open BooksOS Data & Backups Vault.lnk"))
                $vaultLnk.TargetPath = $VaultTarget
                $vaultLnk.Description = "Open protected Algorise BooksOS accounting vault & rolling backups"
                $vaultLnk.Save()
            }
            foreach ($lp in $lnkList) {
                $lnk = $ws.CreateShortcut($lp)
                if ((Test-Path $vbsPath) -and (Test-Path $wscriptExe)) {
                    $lnk.TargetPath = $wscriptExe
                    $lnk.Arguments = "//nologo `"$vbsPath`" --data-dir `"$acctDir`""
                } else {
                    $lnk.TargetPath = $batPath
                    $lnk.Arguments = "--data-dir `"$acctDir`""
                }
                $lnk.WorkingDirectory = $AppRoot
                $lnk.Description = "Algorise BooksOS — Offline GST & Tally Accounting (Vault: $VaultTarget)"
                if ($IconPath -and (Test-Path $IconPath)) {
                    $lnk.IconLocation = "$IconPath,0"
                }
                $lnk.Save()
                AppendLog "Created shortcut: $lp"
            }

            try {
                $uninstReg = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AlgoriseBooksOS"
                New-Item -Path $uninstReg -Force | Out-Null
                $uninstPs = Join-Path $AppRoot "Uninstall_BooksOS.ps1"
                Set-ItemProperty -Path $uninstReg -Name "DisplayName" -Value "Algorise BooksOS (Offline Desktop Edition)"
                Set-ItemProperty -Path $uninstReg -Name "DisplayVersion" -Value "2.0.0"
                Set-ItemProperty -Path $uninstReg -Name "Publisher" -Value "Algorise AI"
                Set-ItemProperty -Path $uninstReg -Name "InstallLocation" -Value $AppRoot
                Set-ItemProperty -Path $uninstReg -Name "NoModify" -Value 1 -Type DWord
                Set-ItemProperty -Path $uninstReg -Name "NoRepair" -Value 1 -Type DWord
                if ($IconPath -and (Test-Path $IconPath)) {
                    Set-ItemProperty -Path $uninstReg -Name "DisplayIcon" -Value "$IconPath,0"
                }
                if (Test-Path $uninstPs) {
                    Set-ItemProperty -Path $uninstReg -Name "UninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$uninstPs`""
                }
                AppendLog "Registered Windows Apps & Features entry."
            } catch {}

            try {
                $sig = '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);'
                $t = Add-Type -MemberDefinition $sig -Name "ShellNotifyBg" -Namespace "BooksOS" -PassThru
                $t::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
            } catch {}

            $sync.RowStates[3] = "done"
            $sync.Pct = 100
            $sync.Stage = "Setup complete!"
            $sync.Done = $true
        } catch {
            $sync.ErrorText = $_.Exception.Message
            AppendLog "EXCEPTION: $($_.Exception.ToString())"
            $sync.Failed = $true
        }
    })
    [void]$ps.AddArgument($AppRoot)
    [void]$ps.AddArgument($vaultTarget)
    [void]$ps.AddArgument($IconPath)
    [void]$ps.AddArgument($doDesktop)
    [void]$ps.AddArgument($doStartMenu)
    [void]$ps.AddArgument($sync)
    [void]$ps.BeginInvoke()
}

$BtnInstallNow.Add_Click({ Run-InstallPipeline })
$BtnInstallRetry.Add_Click({ Run-InstallPipeline })
$BtnInstallPythonWinget.Add_Click({
    $BtnInstallPythonWinget.IsEnabled = $false
    $BtnInstallPythonWinget.Content = "Installing Python 3.11 Automatically..."
    try {
        $wg = Get-Command winget -ErrorAction SilentlyContinue
        if ($wg) {
            Start-Process -FilePath $wg.Source -ArgumentList "install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements" -Wait
        } else {
            $pySetup = Join-Path $env:TEMP "python-3.11.9-amd64.exe"
            Invoke-WebRequest -UseBasicParsing -Uri "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" -OutFile $pySetup
            Start-Process -FilePath $pySetup -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0" -Wait
        }
    } catch {}
    $BtnInstallPythonWinget.IsEnabled = $true
    $BtnInstallPythonWinget.Content = "Install Python 3.11 Automatically"
    Run-InstallPipeline
})

if ($ScreenshotOnly -and $ScreenshotOut) {
    if ($PreviewPage -eq "progress") {
        $PageConfigure.Visibility = "Collapsed"
        $PageProgress.Visibility = "Visible"
        $InstallProgressBar.Value = 68
        $LblPercent.Text = "68%"
        $LblTaskStage.Text = "Configuring protected D:\AlgoriseBooksOS vault..."
        Set-SidebarStep 3
        Apply-RowStyle $TaskRow1 "done" "Isolated local Python runtime"
        Apply-RowStyle $TaskRow2 "done" "Offline desktop engine packages"
        Apply-RowStyle $TaskRow3 "active" "Protected SQLite WAL vault & backups"
        Apply-RowStyle $TaskRow4 "pending" "Desktop & Start Menu icon shortcuts"
    } elseif ($PreviewPage -eq "done") {
        $PageConfigure.Visibility = "Collapsed"
        $PageDone.Visibility = "Visible"
        Set-SidebarStep 5
        $SummaryAppRow.Text = "Application Folder : $AppRoot"
        $SummaryVaultRow.Text = "Data Vault Folder  : $DefaultVault\data\accounting"
        $SummaryBackupRow.Text = "Rolling Backups    : $DefaultVault\rolling_backups"
    }
    $Window.Add_ContentRendered({
        $timerShot = New-Object System.Windows.Threading.DispatcherTimer
        $timerShot.Interval = [TimeSpan]::FromMilliseconds(350)
        $shotAction = {
            param($sender, $ev)
            $sender.Stop()
            $rootEl = [System.Windows.FrameworkElement]$Window.Content
            $rootEl.Measure((New-Object System.Windows.Size($Window.Width, $Window.Height)))
            $rootEl.Arrange((New-Object System.Windows.Rect(0, 0, $Window.Width, $Window.Height)))
            $rootEl.UpdateLayout()
            $rtb = New-Object System.Windows.Media.Imaging.RenderTargetBitmap([int]$rootEl.ActualWidth, [int]$rootEl.ActualHeight, 96, 96, [System.Windows.Media.PixelFormats]::Pbgra32)
            $rtb.Render($rootEl)
            $enc = New-Object System.Windows.Media.Imaging.PngBitmapEncoder
            $enc.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($rtb))
            $fs = [System.IO.File]::Open($ScreenshotOut, [System.IO.FileMode]::Create)
            $enc.Save($fs)
            $fs.Close()
            $Window.Close()
        }.GetNewClosure()
        $timerShot.Add_Tick($shotAction)
        $timerShot.Start()
    })
}

[void]$Window.ShowDialog()
