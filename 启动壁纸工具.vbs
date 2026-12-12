' ===================================================================
'  Zemiok 壁纸轮换工具 - 静默启动（不显示任何控制台窗口）
'  双击本文件即可；也可以用它做开机自启的目标。
' ===================================================================
Option Explicit

Dim fso, shell, baseDir, pyw, candidates, i, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = ""

candidates = Array( _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python314\pythonw.exe", _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python313\pythonw.exe", _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python312\pythonw.exe", _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python311\pythonw.exe", _
    shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python\Python310\pythonw.exe", _
    "C:\Python314\pythonw.exe", _
    "C:\Python313\pythonw.exe", _
    "C:\Python312\pythonw.exe")

For i = 0 To UBound(candidates)
    If pyw = "" Then
        If fso.FileExists(candidates(i)) Then pyw = candidates(i)
    End If
Next

If pyw = "" Then
    ' 退回 PATH 中的 pythonw.exe
    pyw = "pythonw.exe"
End If

cmd = """" & pyw & """ """ & baseDir & "\main.pyw"""
shell.CurrentDirectory = baseDir
shell.Run cmd, 0, False
