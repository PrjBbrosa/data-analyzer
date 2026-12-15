# Read-only UI Automation for a foreground benchmark. The driver supplies
# its own top-level handles and verifies the foreground before every click.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
while ($line = [Console]::ReadLine()) {
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$line)
        $nodes = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                              [System.Windows.Automation.Condition]::TrueCondition)
        $rows = foreach ($node in $nodes) {
            try {
                $current = $node.Current
                $name = $current.Name
                $type = $current.ControlType.ProgrammaticName.Substring(12)
                if (!$name -or $current.IsOffscreen -or
                    $type -notin 'Button','CheckBox','Group','TreeItem','TabItem','Text') {
                    continue
                }
                $r = $current.BoundingRectangle
                if ($r.Width -gt 0 -and $r.Height -gt 0) {
                    ,@($type, $name, $r.X, $r.Y, $r.Width, $r.Height)
                }
            } catch [System.Windows.Automation.ElementNotAvailableException] {
                continue
            }
        }
        [Console]::WriteLine((ConvertTo-Json -InputObject @($rows) -Compress -Depth 3))
    } catch {
        [Console]::WriteLine((ConvertTo-Json -InputObject @{error=$_.Exception.Message} -Compress))
    }
}
