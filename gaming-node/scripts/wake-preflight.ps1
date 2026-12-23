# Wake-on-LAN preflight (TYLKO ODCZYT, PowerShell 5.1, czysty ASCII)
# Skrypt niczego nie modyfikuje - zbiera tylko dane diagnostyczne przed testami WoL.

$ErrorActionPreference = 'Stop'

function Write-Section {
    param(
        [string]$Title,
        [string]$Expected,
        [scriptblock]$Action
    )
    Write-Host ''
    Write-Host "=== $Title ==="
    try {
        & $Action
    } catch {
        Write-Host "[BLAD] Nie udalo sie odczytac sekcji: $($_.Exception.Message)"
    }
    Write-Host "Oczekiwane: $Expected"
}

Write-Host '=== Preflight WoL (tylko odczyt) ==='

Write-Section `
    -Title '1. Dostepne stany zasilania (powercfg /a)' `
    -Expected 'dostepny stan S3 (Standby) lub Modern Standby (S0); bez nieoczekiwanych blokad.' `
    -Action {
        powercfg /a | Out-Host
    }

Write-Section `
    -Title '2. Urzadzenia mogace wybudzac PC (powercfg /devicequery wake_armed)' `
    -Expected 'tylko karta sieciowa (Ethernet); mysz NIE powinna byc na liscie wake_armed.' `
    -Action {
        powercfg /devicequery wake_armed | Out-Host
    }

Write-Section `
    -Title '3. Zrodlo ostatniego wybudzenia (powercfg /lastwake)' `
    -Expected 'po wybudzeniu WoL zrodlem powinna byc karta sieciowa (nie mysz, nie timer, nie USB).' `
    -Action {
        powercfg /lastwake | Out-Host
    }

Write-Section `
    -Title '4. Fast Startup (HiberbootEnabled)' `
    -Expected 'HiberbootEnabled = 0 (Szybkie uruchamianie / Fast Startup wylaczone).' `
    -Action {
        $powerPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power'
        $val = (Get-ItemProperty -Path $powerPath -Name 'HiberbootEnabled' -ErrorAction Stop).HiberbootEnabled
        Write-Host "HiberbootEnabled = $val"
    }

Write-Section `
    -Title '5. Auto-logon (AutoAdminLogon)' `
    -Expected 'informacyjnie: 1 = auto-logon wlaczony, 0 lub brak = wylaczony (haslo nie jest odczytywane).' `
    -Action {
        $winlogonPath = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
        $prop = Get-ItemProperty -Path $winlogonPath -Name 'AutoAdminLogon' -ErrorAction SilentlyContinue
        if ($null -ne $prop -and $null -ne $prop.AutoAdminLogon) {
            Write-Host "AutoAdminLogon = $($prop.AutoAdminLogon)"
        } else {
            Write-Host 'AutoAdminLogon = (nie ustawiono / brak wartosci)'
        }
    }

Write-Section `
    -Title '6. Fizyczne karty sieciowe (MAC) i zarzadzanie energia (Get-NetAdapterPowerManagement)' `
    -Expected 'WakeOnMagicPacket = Enabled na fizycznej karcie Ethernet; zanotuj adres MAC dla WoL.' `
    -Action {
        Write-Host '-- Fizyczne karty sieciowe (MAC) --'
        Get-NetAdapter -Physical -ErrorAction Stop |
            Select-Object Name, InterfaceDescription, Status, MacAddress |
            Format-Table -AutoSize | Out-Host
        Write-Host '-- Zarzadzanie energia kart sieciowych --'
        Get-NetAdapterPowerManagement -ErrorAction Stop |
            Select-Object Name, WakeOnMagicPacket, WakeOnPattern, AllowComputerToTurnOffDevice |
            Format-Table -AutoSize | Out-Host
    }

Write-Section `
    -Title '7. Sterownik karty graficznej (Win32_VideoController)' `
    -Expected 'znana, aktualna wersja sterownika GPU (pomocna przy diagnozie wybudzania obrazu).' `
    -Action {
        Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop |
            Select-Object Name, DriverVersion |
            Format-Table -AutoSize | Out-Host
    }

Write-Host ''
Write-Host '=== Koniec preflightu (niczego nie zmieniono) ==='
