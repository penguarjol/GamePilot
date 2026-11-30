!macro NSIS_HOOK_PREINSTALL
  DetailPrint "Stopping running GamePilot processes..."
  nsExec::Exec 'taskkill /F /IM "clipper-sidecar.exe" /T'
  Pop $0
  nsExec::Exec 'taskkill /F /IM "gamepilot-app.exe" /T'
  Pop $0
  Sleep 500
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  DetailPrint "Stopping running GamePilot processes..."
  nsExec::Exec 'taskkill /F /IM "clipper-sidecar.exe" /T'
  Pop $0
  nsExec::Exec 'taskkill /F /IM "gamepilot-app.exe" /T'
  Pop $0
  Sleep 500
!macroend
