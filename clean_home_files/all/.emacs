;; --- Tweaks --- ;;
;; assume region junior select crane resist
;; Get rid of menu bar

;; Added by Package.el.  This must come before configurations of
;; installed packages.  Don't delete this line.  If you don't want it,
;; just comment it out by adding a semicolon to the start of the line.
;; You may delete these explanatory comments.
(package-initialize)

(menu-bar-mode 0)

;; Smooth scrolling
(setq scroll-step 1)

;; Display line numbers
(global-display-line-numbers-mode 1)

;; Change yes-or-no --> y-or-n
(fset 'yes-or-no-p 'y-or-n-p)

;; Stop making backup files
(setq make-backup-files nil)

;; Query Replace
(global-set-key (kbd "C-q") 'query-replace)

;; Comment
(global-set-key (kbd "C-c :") 'comment-region)
(global-set-key (kbd "C-c !") 'uncomment-region)

;; Get Rid of Ctrl Z
(global-unset-key (kbd "C-z"))

;; Make tabs spaces
(setq-default indent-tabs-mode nil)

;; 4 spaces
(add-hook 'python-mode-hook '(lambda () 
 (setq python-indent 4)))

;; --- Braille --- ;;

;; (load "~/Dropbox/miscellaneous/linux/braille-chords")

;; --- Modes --- ;;

(add-to-list 'auto-mode-alist '(".bashrc\\'"  . shell-script-mode))
(add-to-list 'auto-mode-alist '(".emacs\\'" . lisp-mode))
(add-to-list 'auto-mode-alist '("\\.py\\'"  . python-mode))

(require 'python)
(define-key python-mode-map (kbd "C-c ,") 'python-indent-shift-left)
(define-key python-mode-map (kbd "C-c ;") 'python-indent-shift-right)

;; --- Customize Face --- ;;

(custom-set-variables
 ;; custom-set-variables was added by Custom.
 ;; If you edit it by hand, you could mess it up, so be careful.
 ;; Your init file should contain only one such instance.
 ;; If there is more than one, they won't work right.
 '(inhibit-startup-screen t)
 '(package-selected-packages (quote (auctex))))
(custom-set-faces
 ;; custom-set-faces was added by Custom.
 ;; If you edit it by hand, you could mess it up, so be careful.
 ;; Your init file should contain only one such instance.
 ;; If there is more than one, they won't work right.
 '(completions-first-difference ((t (:inherit bold :foreground "red"))))
 '(font-latex-sectioning-5-face ((t (:foreground "green" :weight bold))))
 '(font-lock-builtin-face ((t (:foreground "color-152" :weight bold))))
 '(font-lock-function-name-face ((t (:foreground "brightblue" :weight bold))))
 '(font-lock-keyword-face ((t (:foreground "brightcyan" :weight bold))))
 '(font-lock-string-face ((t (:foreground "green"))))
 '(font-lock-type-face ((t (:foreground "qForestGreen")))))

(set-face-attribute 'region nil :background "#666" :foreground "#ffffff")
