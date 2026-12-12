Option Explicit
Dim fso, shell, appDir, pywVenv, pywSys, pyCmd, args, i, targetCmd, q
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

q = Chr(34)
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = appDir

args = ""
For i = 0 To WScript.Arguments.Count - 1
    args = args & " " & q & WScript.Arguments(i) & q
Next

pywVenv = fso.BuildPath(appDir, ".venv\Scripts\pythonw.exe")
pyCmd = ""

If fso.FileExists(pywVenv) Then
    pyCmd = q & pywVenv & q
Else
    On Error Resume Next
    Dim execRes, outPath
    Set execRes = shell.Exec("where pythonw.exe")
    outPath = Trim(Split(execRes.StdOut.ReadAll(), vbCrLf)(0))
    If Err.Number = 0 And Len(outPath) > 0 And fso.FileExists(outPath) Then
        pyCmd = q & outPath & q
    End If
    On Error GoTo 0
End If

If Len(pyCmd) = 0 Then
    Dim pyBat
    pyBat = fso.BuildPath(appDir, "Launch_BooksOS.bat")
    If fso.FileExists(pyBat) Then
        shell.Run q & pyBat & q & args, 1, False
    Else
        MsgBox "Algorise BooksOS runtime is not configured yet. Please run Setup_Offline_Desktop.bat first.", vbExclamation, "Algorise BooksOS"
    End If
Else
    targetCmd = pyCmd & " " & q & fso.BuildPath(appDir, "booksos_desktop.py") & q & args
    shell.Run targetCmd, 0, False
End If
